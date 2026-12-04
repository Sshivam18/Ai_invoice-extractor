# Invoice Data Extraction and SQL Reporting

A beginner-friendly Streamlit app that reads PDF invoices, extracts key fields with
Gemini, checks the extracted totals in Python, stores the results in SQLite, and
displays a reporting dashboard.

## Setup

1. Install Python 3.10 or later.
2. Install the app dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Add your Gemini API key to `.env`, replacing the placeholder:

   ```text
   GEMINI_API_KEY=your_api_key
   ```

   The app loads `.env` with `python-dotenv` and reads the key with
   `os.getenv("GEMINI_API_KEY")`.    When deploying to Streamlit Community Cloud, add `GEMINI_API_KEY` to the
   app's secrets settings, for example:

   ```toml
   GEMINI_API_KEY = "your_api_key"
   ```

   The app checks the environment variable first, then Streamlit secrets.
4. Start the dashboard:

   ```bash
   streamlit run app.py
   ```

## How it works

- **LLM structured extraction:** The app extracts text from each uploaded PDF
  with `pypdf` and sends it to the `gemini-3.5-flash-lite` model through the
  Google GenAI SDK. A Pydantic schema requests the vendor name, invoice number,
  ISO-formatted invoice date, subtotal, GST amount, and total amount as JSON.
- **Python validation:** Pydantic validates and normalizes monetary values,
  including removing currency symbols and grouping commas, and checks that the
  invoice date uses `YYYY-MM-DD`. Python then compares subtotal plus GST with
  the total. A difference of at most ₹1.00 is marked **Verified**; otherwise,
  the row is marked **Needs Review (Math Mismatch)**.
- **SQLite storage:** Extracted rows are saved in the local `invoices.db` file
  in an `invoices` table. The invoice number has a unique constraint, and
  `INSERT OR IGNORE` prevents duplicate invoice numbers from being added.
- **Streamlit reporting dashboard:** The dashboard shows invoice count,
  verified spend, and flagged count; charts spend by vendor; and provides a
  status filter, results table, and CSV download.

The `.env` file and local database are excluded from Git by `.gitignore`.
