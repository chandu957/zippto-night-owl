import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(page_title="Zippto Night Owl", page_icon="🦉", layout="wide")

DATA_DIR = Path(__file__).parent / "data"
LAUNCH = pd.Timestamp("2026-09-28 00:00:00")

CITY_MAP = {
    "bengaluru": "Bengaluru", "bangalore": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai",
    "gurugram": "Gurugram", "gurgaon": "Gurugram",
    "hyderabad": "Hyderabad", "hyd": "Hyderabad",
}

@st.cache_data(show_spinner="Loading and cleaning the order data...")
def load_and_analyse():
    def load_csv(name):
        df = pd.read_csv(DATA_DIR / name, dtype=str, keep_default_na=False)
        return df.apply(lambda col: col.str.strip())

    orders = load_csv("orders.csv")
    stores = load_csv("stores.csv")
    experiment = load_csv("experiment_assignment.csv")
    costs = json.loads((DATA_DIR / "cost_sheet.json").read_text(encoding="utf-8"))
    rider_costs = pd.read_csv(DATA_DIR / "cost_rider_by_hour.csv").set_index("hour")["rider_cost_per_order"]

    log = {"raw_rows": len(orders)}
    orders["is_refund"] = orders["order_id"].str.endswith("-R")
    orders["base_id"] = orders["order_id"].str.replace("-R", "", regex=False)
    utc = orders["created_at"].str.endswith("Z")
    log["raw_rows_utc"] = int(utc.sum())

    parsed = pd.to_datetime(
        orders["created_at"].str.replace("Z", "", regex=False).str.replace("T", " ", regex=False),
        errors="coerce"
    )
    orders["ts"] = parsed.where(~utc, parsed + pd.Timedelta(hours=5, minutes=30))
    log["invalid_timestamps"] = int(orders["ts"].isna().sum())
    orders = orders[orders["ts"].notna()].copy()

    log["test_rows"] = int(orders["is_test"].eq("True").sum())
    orders = orders[~orders["is_test"].eq("True")].copy()

    orders["city_c"] = orders["city"].str.lower().map(CITY_MAP)
    if orders["city_c"].isna().any():
        unknown = sorted(orders.loc[orders["city_c"].isna(), "city"].unique().tolist())
        raise ValueError(f"Unmapped city values found: {unknown}")

    store_city = dict(zip(stores["store_id"], stores["city"]))
    log["city_mismatch_vs_store"] = int((orders["store_id"].map(store_city) != orders["city_c"]).sum())

    base = orders[~orders["is_refund"]].copy()
    refunds = orders[orders["is_refund"]].copy()
    dup_base = base.duplicated("base_id", keep="first")
    dup_refund = refunds.duplicated("order_id", keep="first")
    log["duplicate_base_rows"] = int(dup_base.sum())
    log["duplicate_refund_rows"] = int(dup_refund.sum())
    base = base[~dup_base].copy()
    refunds = refunds[~dup_refund].copy()
    log["duplicates_removed_total"] = log["duplicate_base_rows"] + log["duplicate_refund_rows"]

    for col in ["gmv", "discount", "delivery_fee", "promised_minutes", "delivered_minutes"]:
        base[col] = pd.to_numeric(base[col], errors="coerce")
    refunds["gmv"] = pd.to_numeric(refunds["gmv"], errors="coerce")
    refund_by_order = refunds.groupby("base_id")["gmv"].sum()

    delivered = base[base["status"].eq("DELIVERED")].copy()
    delivered["refund_amt"] = delivered["order_id"].map(refund_by_order).fillna(0.0)
    delivered["net_gmv"] = delivered["gmv"] + delivered["refund_amt"]
    delivered["hour"] = delivered["ts"].dt.hour
    delivered["is_night"] = delivered["hour"].between(0, 3)
    delivered["since_launch"] = delivered["ts"] >= LAUNCH
    delivered["rider_cost"] = delivered["hour"].map(rider_costs)
    delivered["net_revenue"] = costs["gross_margin_on_goods"] * (delivered["gmv"] - delivered["discount"]) + delivered["delivery_fee"]
    delivered["cm_before_store"] = delivered["net_revenue"] - delivered["rider_cost"] - costs["packaging_cost_per_order"]
    delivered["on_time"] = delivered["delivered_minutes"] <= delivered["promised_minutes"]
    delivered["city"] = delivered["city_c"]

    enabled_stores = stores[stores["night_enabled"].eq("True")]
    last_ts = orders["ts"].max()
    complete_nights = [
        date for date in pd.date_range(LAUNCH.normalize(), last_ts.normalize())
        if date + pd.Timedelta(hours=4) <= last_ts
    ]
    n_nights = len(complete_nights)
    all_store_pool = len(enabled_stores) * n_nights * costs["night_store_cost_per_store_per_night_inr"]
    city_store_pool = enabled_stores.groupby("city").size() * n_nights * costs["night_store_cost_per_store_per_night_inr"]

    since = delivered[delivered["since_launch"]].copy()
    night = since[since["is_night"]].copy()
    day = since[~since["is_night"]].copy()

    city_gmv = since.groupby("city", as_index=False).agg(net_gmv=("net_gmv", "sum")).sort_values("net_gmv", ascending=False)
    city_cm_rows = []
    for city, group in night.groupby("city"):
        pool = float(city_store_pool.get(city, 0))
        city_cm_rows.append({"City": city, "Night CM / order (₹)": (group["cm_before_store"].sum() - pool) / len(group)})
    city_cm = pd.DataFrame(city_cm_rows).sort_values("Night CM / order (₹)")

    # Experiment denominator is all assigned users, including users with zero night orders.
    group_map = experiment.set_index("customer_id")["experiment_group"]
    night_orders_by_group = night.assign(experiment_group=night["customer_id"].map(group_map)).groupby("experiment_group").size()
    assigned_users = experiment["experiment_group"].value_counts()
    exp_table = pd.DataFrame({
        "Night orders": night_orders_by_group,
        "Assigned users": assigned_users
    }).fillna(0)
    exp_table["Orders per assigned user"] = exp_table["Night orders"] / exp_table["Assigned users"]
    exp_table = exp_table.rename_axis("Group").reset_index()

    metrics = {
        "delivered_all": len(delivered),
        "night_share": len(night) / len(since) * 100 if len(since) else 0,
        "night_aov": night["gmv"].mean(),
        "day_aov": day["gmv"].mean(),
        "night_ontime": night["on_time"].mean() * 100,
        "day_ontime": day["on_time"].mean() * 100,
        "night_cm": (night["cm_before_store"].sum() - all_store_pool) / len(night),
        "day_cm": day["cm_before_store"].mean(),
        "night_refund_rate": -night["refund_amt"].sum() / night["gmv"].sum() * 100,
        "day_refund_rate": -day["refund_amt"].sum() / day["gmv"].sum() * 100,
        "night_repeat_rate": (night.groupby("customer_id").size().ge(2).mean() * 100),
        "night_customers": night["customer_id"].nunique(),
        "night_orders": len(night),
        "day_orders": len(day),
        "night_store_count": len(enabled_stores),
        "n_nights": n_nights,
        "last_ts": str(last_ts),
        "night_cm_refunds_included": (night["cm_before_store"].sum() + night["refund_amt"].sum() - all_store_pool) / len(night),
        "day_cm_refunds_included": (day["cm_before_store"].sum() + day["refund_amt"].sum()) / len(day),
    }
    return delivered, since, night, day, city_gmv, city_cm, exp_table, metrics, log

try:
    delivered, since, night, day, city_gmv, city_cm, exp_table, m, log = load_and_analyse()
except Exception as exc:
    st.error(f"Could not load the dataset: {exc}")
    st.info("Check that the original CSV and JSON files are inside the project's data folder.")
    st.stop()

st.title("🦉 Zippto Night Owl")
st.caption("Are late-night orders making or losing money? | Data Analyst – Round 2")
st.markdown("**Analysis window:** 28 Sep 2026 launch onward · **Night:** 00:00–03:59 IST · **Scope:** cleaned delivered orders")

with st.sidebar:
    st.header("Dashboard guide")
    st.write("Use the sections below to review order volume, city performance, service levels, contribution margin and the experiment.")
    st.caption("Source: supplied Zippto Night Owl v1.1 dataset and cost files.")
    st.metric("Raw order rows", f"{log['raw_rows']:,}")
    st.metric("Duplicates removed", f"{log['duplicates_removed_total']:,}")
    st.metric("UTC-stamped raw rows", f"{log['raw_rows_utc']:,}")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Delivered orders · all 16 weeks", f"{m['delivered_all']:,}")
c2.metric("Night order share", f"{m['night_share']:.2f}%")
c3.metric("Night AOV", f"₹{m['night_aov']:,.2f}", delta=f"Day ₹{m['day_aov']:,.2f}", delta_color="off")
c4.metric("Night CM / order", f"₹{m['night_cm']:,.2f}", delta=f"Day ₹{m['day_cm']:,.2f}", delta_color="off")

st.divider()
st.subheader("1. Night vs day performance")
perf = pd.DataFrame({
    "Period": ["Night", "Day"],
    "Orders": [m["night_orders"], m["day_orders"]],
    "AOV (₹)": [m["night_aov"], m["day_aov"]],
    "On-time (%)": [m["night_ontime"], m["day_ontime"]],
    "CM / order (₹)": [m["night_cm"], m["day_cm"]],
    "Refund rate (%)": [m["night_refund_rate"], m["day_refund_rate"]],
})
st.dataframe(perf.style.format({
    "Orders": "{:,.0f}", "AOV (₹)": "₹{:,.2f}", "On-time (%)": "{:.2f}%",
    "CM / order (₹)": "₹{:,.2f}", "Refund rate (%)": "{:.2f}%"
}), use_container_width=True, hide_index=True)

left, right = st.columns(2)
with left:
    st.markdown("**Contribution margin per order**")
    cm_plot = px.bar(perf, x="Period", y="CM / order (₹)", color="Period", text_auto=".2f",
                     title="Night is compared with day")
    st.plotly_chart(cm_plot, use_container_width=True)
with right:
    st.markdown("**On-time delivery rate**")
    ot_plot = px.bar(perf, x="Period", y="On-time (%)", color="Period", text_auto=".2f",
                     range_y=[0, 100], title="Delivered within promised minutes")
    st.plotly_chart(ot_plot, use_container_width=True)

st.divider()
st.subheader("2. City performance since launch")
left, right = st.columns(2)
with left:
    gmv_plot = px.bar(city_gmv, x="city", y="net_gmv", text_auto=",.0f",
                      title="Net GMV by city (₹)", labels={"city":"City", "net_gmv":"Net GMV (₹)"})
    st.plotly_chart(gmv_plot, use_container_width=True)
    st.dataframe(city_gmv.rename(columns={"city":"City", "net_gmv":"Net GMV (₹)"}).style.format({"Net GMV (₹)":"₹{:,.0f}"}),
                 use_container_width=True, hide_index=True)
with right:
    cm_city_plot = px.bar(city_cm, x="City", y="Night CM / order (₹)", text_auto=".2f",
                          title="Night contribution margin by city (₹)")
    st.plotly_chart(cm_city_plot, use_container_width=True)
    if not city_cm.empty:
        worst = city_cm.iloc[0]
        st.warning(f"Worst night CM city: **{worst['City']}** at **₹{worst['Night CM / order (₹)']:.2f} per order**.")

st.divider()
st.subheader("3. Customer repeat and refunds")
a, b, c = st.columns(3)
a.metric("Night customers", f"{m['night_customers']:,}")
b.metric("Night repeat rate", f"{m['night_repeat_rate']:.2f}%", help="Customers with 2 or more night orders divided by customers with at least one night order.")
c.metric("Night refund rate", f"{m['night_refund_rate']:.2f}%", delta=f"Day {m['day_refund_rate']:.2f}%", delta_color="inverse")

st.divider()
st.subheader("4. Free-delivery experiment")
st.dataframe(exp_table.style.format({
    "Night orders":"{:,.0f}", "Assigned users":"{:,.0f}", "Orders per assigned user":"{:.5f}"
}), use_container_width=True, hide_index=True)
rates = dict(zip(exp_table["Group"], exp_table["Orders per assigned user"]))
if "free_delivery" in rates and "control" in rates and rates["control"]:
    lift = (rates["free_delivery"] / rates["control"] - 1) * 100
    st.metric("Free-delivery lift in night orders per assigned user", f"{lift:+.2f}%")
    st.caption("This is an order-frequency comparison. It does not by itself prove incremental profit or explain the causal mechanism.")

st.divider()
st.subheader("5. Data quality and methodology")
quality = pd.DataFrame([
    ["Raw order rows", log["raw_rows"]],
    ["Test rows removed", log["test_rows"]],
    ["Duplicate base order rows removed", log["duplicate_base_rows"]],
    ["Duplicate refund rows removed", log["duplicate_refund_rows"]],
    ["Total duplicate rows removed", log["duplicates_removed_total"]],
    ["UTC-stamped raw rows converted to IST", log["raw_rows_utc"]],
    ["City mismatches vs store master", log["city_mismatch_vs_store"]],
    ["Night-enabled stores", m["night_store_count"]],
    ["Complete night periods charged", m["n_nights"]],
], columns=["Check", "Result"])
st.dataframe(quality, use_container_width=True, hide_index=True)

st.markdown("""
**Contribution margin method used in this dashboard**

Net revenue = 22% × (GMV − discount) + delivery fee.  
Pre-store contribution = net revenue − rider cost − ₹7 packaging.  
Night store cost = ₹2,300 × each night-enabled store × each complete night since launch; the total pool is allocated across all night orders, including the cost of store-nights with zero orders.

**Refund sensitivity:** the primary CM shown above follows the supplied analysis script's method (refunds are not deducted from CM). If refunds are also deducted, the calculated night/day CM changes to **₹{:.2f} / ₹{:.2f}** per order. Confirm the intended treatment with the challenge evaluator before final submission.

Latest timestamp used: `{}`.
""".format(m["night_cm_refunds_included"], m["day_cm_refunds_included"], m["last_ts"]))

st.caption("Built for the Zippto Night Owl Round 2 analysis. Review the source code and verify every metric before publishing.")
