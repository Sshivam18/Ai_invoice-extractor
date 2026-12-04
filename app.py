import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pypdf import PdfReader
from streamlit.errors import StreamlitSecretNotFoundError


DATABASE_PATH = Path(__file__).with_name("invoices.db")
MODEL_NAME = "gemini-3.5-flash-lite"
STATUSES = ("All", "Verified", "Needs Review (Math Mismatch)")


class InvoiceData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_name: str = Field(description="Name of the invoice vendor")
    invoice_number: str = Field(description="Invoice number as printed")
    invoice_date: str = Field(description="Invoice date formatted as YYYY-MM-DD")
    subtotal: float = Field(description="Invoice subtotal before GST")
    gst_amount: float = Field(description="Total GST amount")
    total_amount: float = Field(description="Final invoice total")

    @field_validator("invoice_date")
    @classmethod
    def validate_invoice_date(cls, value: str) -> str:
        parsed_date = datetime.strptime(value, "%Y-%m-%d")
        if parsed_date.strftime("%Y-%m-%d") != value:
            raise ValueError("Invoice date must use YYYY-MM-DD format")
        return value

    @field_validator("subtotal", "gst_amount", "total_amount", mode="before")
    @classmethod
    def clean_currency_amount(cls, value: Any) -> float:
        if isinstance(value, (int, float)):
            return float(value)
        cleaned_value = re.sub(r"[^\d.\-]", "", str(value))
        if not cleaned_value:
            raise ValueError("Amount does not contain a numeric value")
        return float(cleaned_value)


def initialize_database() -> None:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS invoices (
                    vendor_name TEXT NOT NULL,
                    invoice_number TEXT NOT NULL UNIQUE,
                    invoice_date TEXT NOT NULL,
                    subtotal REAL NOT NULL,
                    gst_amount REAL NOT NULL,
                    total_amount REAL NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )


def extract_invoice_text(pdf_file: Any) -> str:
    reader = PdfReader(pdf_file)
    pages = [page.extract_text() or "" for page in reader.pages]
    text = "\n".join(pages).strip()
    if not text:
        raise ValueError("No readable text was found in this PDF.")
    return text


def extract_invoice_data(client: genai.Client, invoice_text: str) -> InvoiceData:
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=(
            "Extract the invoice fields from the text below. Normalize the "
            "invoice date to YYYY-MM-DD. Return monetary values as numbers. "
            "Do not guess missing values; report them as empty strings or zero "
            "as appropriate.\n\n"
            f"Invoice text:\n{invoice_text}"
        ),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=InvoiceData.model_json_schema(),
        ),
    )
    if response.parsed is not None:
        return InvoiceData.model_validate(response.parsed)
    if response.text:
        return InvoiceData.model_validate_json(response.text)
    raise ValueError("Gemini returned no structured invoice data.")


def save_invoice(invoice: InvoiceData) -> tuple[str, bool]:
    verified = abs(
        (invoice.subtotal + invoice.gst_amount) - invoice.total_amount
    ) <= 1.0
    status = "Verified" if verified else "Needs Review (Math Mismatch)"
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO invoices (
                    vendor_name, invoice_number, invoice_date, subtotal,
                    gst_amount, total_amount, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice.vendor_name,
                    invoice.invoice_number,
                    invoice.invoice_date,
                    invoice.subtotal,
                    invoice.gst_amount,
                    invoice.total_amount,
                    status,
                ),
            )
            return status, cursor.rowcount == 1


def load_invoices() -> pd.DataFrame:
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        return pd.read_sql_query(
            """
            SELECT vendor_name, invoice_number, invoice_date, subtotal,
                   gst_amount, total_amount, status
            FROM invoices
            ORDER BY invoice_date DESC, invoice_number
            """,
            connection,
        )


def get_api_key() -> str | None:
    api_key = os.getenv("GEMINI_API_KEY")
    if api_key:
        return api_key
    try:
        return st.secrets["GEMINI_API_KEY"]
    except (KeyError, StreamlitSecretNotFoundError):
        return None


def show_dashboard() -> None:
    st.header("Reporting Dashboard")
    invoices = load_invoices()

    total_count = len(invoices)
    verified = invoices[invoices["status"] == "Verified"]
    verified_spend = float(verified["total_amount"].sum())
    flagged_count = int(
        (invoices["status"] == "Needs Review (Math Mismatch)").sum()
    )

    metric_columns = st.columns(3)
    metric_columns[0].metric("Total Invoices Processed", total_count)
    metric_columns[1].metric(
        "Total Verified Spend (₹)", f"₹{verified_spend:,.2f}"
    )
    metric_columns[2].metric("Flagged for Review", flagged_count)

    st.subheader("Vendor-wise Spend")
    if invoices.empty:
        st.info("Upload invoices to see the reporting dashboard.")
    else:
        vendor_spend = (
            invoices.groupby("vendor_name")["total_amount"]
            .sum()
            .sort_values(ascending=False)
        )
        st.bar_chart(vendor_spend)

    selected_status = st.selectbox("Filter by status", STATUSES)
    filtered_invoices = invoices
    if selected_status != "All":
        filtered_invoices = invoices[invoices["status"] == selected_status]

    st.subheader("Invoice Records")
    st.dataframe(filtered_invoices, use_container_width=True, hide_index=True)
    st.download_button(
        "Download filtered results as CSV",
        data=filtered_invoices.to_csv(index=False).encode("utf-8"),
        file_name="invoice_report.csv",
        mime="text/csv",
    )


def main() -> None:
    load_dotenv()
    st.set_page_config(page_title="Invoice Extraction & Reporting", page_icon="🧾")
    st.title("Invoice Data Extraction & SQL Reporting")
    st.write(
        "Upload one or more PDF invoices. Gemini extracts the fields, Python "
        "checks the totals, and the results are saved for reporting."
    )

    initialize_database()
    uploaded_files = st.file_uploader(
        "Choose PDF invoices",
        type=["pdf"],
        accept_multiple_files=True,
    )

    if st.button("Extract and save invoices", disabled=not uploaded_files):
        api_key = get_api_key()
        if not api_key or api_key == "PASTE_MY_KEY_HERE":
            st.error(
                "GEMINI_API_KEY is missing. Add your key to .env locally or "
                "add it to Streamlit Cloud secrets."
            )
        else:
            client = genai.Client(api_key=api_key)
            for pdf_file in uploaded_files:
                try:
                    invoice_text = extract_invoice_text(pdf_file)
                    invoice = extract_invoice_data(client, invoice_text)
                    status, inserted = save_invoice(invoice)
                    if inserted:
                        st.success(
                            f"{pdf_file.name}: saved as {status} "
                            f"(invoice {invoice.invoice_number})."
                        )
                    else:
                        st.info(
                            f"{pdf_file.name}: invoice number "
                            f"{invoice.invoice_number} already exists; skipped."
                        )
                except Exception as error:
                    st.error(f"{pdf_file.name}: could not process invoice: {error}")

    show_dashboard()


if __name__ == "__main__":
    main()
