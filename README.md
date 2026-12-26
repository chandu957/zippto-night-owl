# Zippto Night Owl Dashboard

A Streamlit dashboard for the Zippto Night Owl Round 2 data-analysis challenge.

## Run on your laptop

1. Install Python 3.10 or newer.
2. Extract this ZIP file.
3. Open Command Prompt / Terminal inside the extracted `zippto_night_owl_dashboard` folder.
4. Install packages:

   ```bash
   python -m pip install -r requirements.txt
   ```

5. Start the dashboard:

   ```bash
   streamlit run app.py
   ```

6. It opens in your browser. Keep the terminal window open while using it.

## Folder structure

- `app.py` – dashboard and analysis code
- `data/` – original supplied CSV and JSON data files
- `requirements.txt` – Python packages

## Important methodology note

The primary contribution-margin calculation follows the supplied analysis script:
`22% × (GMV - discount) + delivery fee - rider cost - packaging`, then subtracts the night-store cost pool for night orders. Refunds are shown separately as a sensitivity because the challenge wording may be interpreted as including them in contribution margin. Confirm this treatment before final submission.

## Publish later

For a public dashboard, push this project to a public GitHub repository and deploy it with Streamlit Community Cloud. Do not publish personal credentials or private data.
