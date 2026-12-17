from pathlib import Path
from io import BytesIO
from urllib.parse import urlparse
import ipaddress
import socket
import json

import numpy as np
import pandas as pd
import requests
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from flask import Flask, render_template, request, redirect, url_for, flash, send_file, session
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "data"
UPLOAD_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = "replace-with-a-long-random-secret-before-deployment"
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
MAX_API_BYTES = 5 * 1024 * 1024
MAX_API_ROWS = 50000
SAMPLE_PATH = UPLOAD_DIR / "sample_sales_data.csv"


def normalize_columns(df):
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    aliases = {
        "order id": "Order_ID", "order_id": "Order_ID", "orderid": "Order_ID",
        "product name": "Product", "item": "Product",
        "city name": "City", "units": "Quantity", "qty": "Quantity",
        "unit price": "Unit_Price", "price": "Unit_Price",
        "order date": "Date", "sales date": "Date",
        "sales": "Revenue", "amount": "Revenue", "total": "Revenue"
    }
    rename = {}
    for col in df.columns:
        key = col.lower().replace("-", " ").strip()
        if key in aliases:
            rename[col] = aliases[key]
    return df.rename(columns=rename)


def clean_dataframe(raw_df):
    df = normalize_columns(raw_df)
    original_rows = len(df)
    for col in ["Product", "Category", "City"]:
        if col in df.columns:
            df[col] = df[col].astype("string").str.strip().replace("", pd.NA).fillna("Unknown")
    if "Date" in df.columns:
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    for col in ["Quantity", "Unit_Price", "Revenue"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "Quantity" in df.columns:
        df["Quantity"] = df["Quantity"].fillna(0).clip(lower=0)
    if "Unit_Price" in df.columns:
        df["Unit_Price"] = df["Unit_Price"].fillna(0).clip(lower=0)
    if "Revenue" not in df.columns and {"Quantity", "Unit_Price"}.issubset(df.columns):
        df["Revenue"] = df["Quantity"] * df["Unit_Price"]
    elif "Revenue" in df.columns:
        if {"Quantity", "Unit_Price"}.issubset(df.columns):
            df["Revenue"] = df["Revenue"].fillna(df["Quantity"] * df["Unit_Price"])
        else:
            df["Revenue"] = df["Revenue"].fillna(0).clip(lower=0)
    before_dedup = len(df)
    df = df.drop_duplicates().copy()
    duplicates_removed = before_dedup - len(df)
    return df, original_rows, duplicates_removed


def load_active_dataframe():
    path = Path(session.get("dataset_path", str(SAMPLE_PATH)))
    if not path.exists():
        path = SAMPLE_PATH
    raw = pd.read_csv(path)
    return clean_dataframe(raw)


def safe_api_url(url):
    """Restrict API imports to public HTTP(S) hosts to reduce SSRF risk."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Use a valid public http:// or https:// API URL.")
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain"):
        raise ValueError("Localhost URLs are not allowed.")
    try:
        addresses = socket.getaddrinfo(host, None)
        for item in addresses:
            ip = ipaddress.ip_address(item[4][0])
            if not ip.is_global:
                raise ValueError("Private or local network addresses are not allowed.")
    except socket.gaierror:
        raise ValueError("The API hostname could not be resolved.")
    return parsed.geturl()


def json_to_dataframe(payload):
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        # Support common REST API response wrappers.
        records = None
        for key in ("data", "results", "items", "records"):
            if isinstance(payload.get(key), list):
                records = payload[key]
                break
        if records is None:
            records = [payload]
    else:
        raise ValueError("The API must return a JSON object or a list of objects.")
    if not records:
        raise ValueError("The API returned an empty list.")
    if len(records) > MAX_API_ROWS:
        raise ValueError(f"API response is too large (maximum {MAX_API_ROWS:,} rows).")
    df = pd.json_normalize(records)
    if df.empty:
        raise ValueError("No tabular records were found in the API response.")
    return df


def filtered_dataframe(df, args):
    result = df.copy()
    city = args.get("city", "All")
    category = args.get("category", "All")
    product = args.get("product", "All")
    if city != "All" and "City" in result:
        result = result[result["City"].astype(str) == city]
    if category != "All" and "Category" in result:
        result = result[result["Category"].astype(str) == category]
    if product != "All" and "Product" in result:
        result = result[result["Product"].astype(str) == product]
    start = args.get("start_date")
    end = args.get("end_date")
    if "Date" in result and result["Date"].notna().any():
        if start:
            result = result[result["Date"] >= pd.to_datetime(start, errors="coerce")]
        if end:
            result = result[result["Date"] <= pd.to_datetime(end, errors="coerce") + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)]
    return result


def build_analytics(df, original_rows, duplicates_removed):
    revenue = float(df["Revenue"].fillna(0).sum()) if "Revenue" in df else 0.0
    orders = int(df["Order_ID"].nunique()) if "Order_ID" in df else int(len(df))
    units = float(df["Quantity"].fillna(0).sum()) if "Quantity" in df else 0.0
    avg_order = revenue / orders if orders else 0
    products = df.groupby("Product")["Revenue"].sum().sort_values(ascending=False).head(10) if {"Product","Revenue"}.issubset(df.columns) else pd.Series(dtype=float)
    cities = df.groupby("City")["Revenue"].sum().sort_values(ascending=False).head(10) if {"City","Revenue"}.issubset(df.columns) else pd.Series(dtype=float)
    categories = df.groupby("Category")["Revenue"].sum().sort_values(ascending=False).head(10) if {"Category","Revenue"}.issubset(df.columns) else pd.Series(dtype=float)
    monthly = {}
    if {"Date","Revenue"}.issubset(df.columns):
        dated = df.dropna(subset=["Date"]).copy()
        if not dated.empty:
            monthly_series = dated.set_index("Date").resample("MS")["Revenue"].sum()
            monthly = {d.strftime("%b %Y"): round(float(v), 2) for d,v in monthly_series.items()}
    correlation = None
    numeric = df.select_dtypes(include=[np.number])
    if numeric.shape[1] >= 2:
        corr = numeric.corr(numeric_only=True).round(3)
        correlation = {"labels": list(corr.columns), "values": corr.fillna(0).values.tolist()}
    top_product = str(products.index[0]) if len(products) else "—"
    top_city = str(cities.index[0]) if len(cities) else "—"
    insights = [
        f"Top revenue-generating product: {top_product}.",
        f"Top revenue-generating city: {top_city}.",
        f"{duplicates_removed} duplicate row(s) were removed during cleaning.",
    ]
    if monthly:
        vals = list(monthly.values())
        if len(vals) >= 2:
            change = vals[-1] - vals[-2]
            insights.append(f"Latest month revenue changed by ₹{change:,.2f} compared with the previous month.")
    return {
        "rows": int(len(df)), "original_rows": int(original_rows),
        "duplicates_removed": int(duplicates_removed), "orders": orders,
        "units": round(units,2), "revenue": round(revenue,2),
        "average_order_value": round(avg_order,2),
        "products": {str(k): round(float(v),2) for k,v in products.items()},
        "cities": {str(k): round(float(v),2) for k,v in cities.items()},
        "categories": {str(k): round(float(v),2) for k,v in categories.items()},
        "monthly": monthly, "correlation": correlation, "insights": insights,
        "columns": list(df.columns)
    }


def current_filters():
    return {k: request.args.get(k, "All" if k in ("city","category","product") else "")
            for k in ("city","category","product","start_date","end_date")}


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        uploaded = request.files.get("dataset")
        if not uploaded or not uploaded.filename:
            flash("Choose a CSV file to upload.", "error")
            return redirect(url_for("index"))
        if not uploaded.filename.lower().endswith(".csv"):
            flash("Only CSV files are supported.", "error")
            return redirect(url_for("index"))
        target = UPLOAD_DIR / "uploaded_dataset.csv"
        uploaded.save(target)
        try:
            pd.read_csv(target, nrows=5)
        except Exception as exc:
            target.unlink(missing_ok=True)
            flash(f"Could not read this CSV: {exc}", "error")
            return redirect(url_for("index"))
        session["dataset_path"] = str(target)
        session["dataset_name"] = uploaded.filename
        flash("CSV uploaded successfully.", "success")
        return redirect(url_for("index"))

    try:
        df, original_rows, duplicates = load_active_dataframe()
        filters = current_filters()
        filtered = filtered_dataframe(df, filters)
        summary = build_analytics(filtered, original_rows, duplicates)
        date_min = df["Date"].min().strftime("%Y-%m-%d") if "Date" in df and df["Date"].notna().any() else ""
        date_max = df["Date"].max().strftime("%Y-%m-%d") if "Date" in df and df["Date"].notna().any() else ""
        choices = {
            "cities": sorted(df["City"].dropna().astype(str).unique().tolist()) if "City" in df else [],
            "categories": sorted(df["Category"].dropna().astype(str).unique().tolist()) if "Category" in df else [],
            "products": sorted(df["Product"].dropna().astype(str).unique().tolist()) if "Product" in df else []
        }
        preview = filtered.head(20).copy()
        if "Date" in preview:
            preview["Date"] = preview["Date"].astype(str).replace("NaT", "")
        table = preview.to_html(index=False, classes="data-table", border=0, na_rep="—")
        return render_template("index.html", summary=summary, table=table,
            dataset_name=session.get("dataset_name", "Sample sales dataset"),
            filters=filters, choices=choices, date_min=date_min, date_max=date_max,
            row_count=len(filtered))
    except Exception as exc:
        flash(f"Dataset processing error: {exc}", "error")
        return render_template("index.html", summary=None, table=None,
            dataset_name="No dataset", filters={}, choices={}, date_min="", date_max="", row_count=0)


@app.route("/api/import", methods=["POST"])
def api_import():
    api_url = request.form.get("api_url", "").strip()
    if not api_url:
        flash("Enter a REST API URL.", "error")
        return redirect(url_for("index"))
    try:
        validated = safe_api_url(api_url)
        response = requests.get(validated, headers={"Accept":"application/json"},
                                timeout=(5, 15), stream=True)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").lower()
        if "json" not in content_type:
            raise ValueError("The endpoint did not return a JSON content type.")
        chunks, total = [], 0
        for chunk in response.iter_content(65536):
            total += len(chunk)
            if total > MAX_API_BYTES:
                raise ValueError("API response exceeds the 5 MB limit.")
            chunks.append(chunk)
        payload = json.loads(b"".join(chunks).decode(response.encoding or "utf-8"))
        api_df = json_to_dataframe(payload)
        api_path = UPLOAD_DIR / "api_import.csv"
        api_df.to_csv(api_path, index=False)
        session["dataset_path"] = str(api_path)
        session["dataset_name"] = f"API import ({urlparse(validated).hostname})"
        flash(f"Imported {len(api_df):,} records from the REST API.", "success")
    except Exception as exc:
        flash(f"API import failed: {exc}", "error")
    return redirect(url_for("index"))


@app.route("/download/cleaned")
def download_cleaned():
    df, _, _ = load_active_dataframe()
    df = filtered_dataframe(df, current_filters())
    out = BytesIO()
    df.to_csv(out, index=False)
    out.seek(0)
    return send_file(out, mimetype="text/csv", as_attachment=True, download_name="cleaned_sales_data.csv")


@app.route("/download/excel")
def download_excel():
    df, _, _ = load_active_dataframe()
    df = filtered_dataframe(df, current_filters())
    out = BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Cleaned Data")
        summary = build_analytics(df, len(df), 0)
        pd.DataFrame([{"Metric":k, "Value":v} for k,v in {
            "Rows":summary["rows"], "Orders":summary["orders"], "Units":summary["units"],
            "Revenue":summary["revenue"], "Average Order Value":summary["average_order_value"]
        }.items()]).to_excel(writer, index=False, sheet_name="Summary")
    out.seek(0)
    return send_file(out, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name="sales_analysis.xlsx")


@app.route("/report/pdf")
def download_pdf():
    df, original_rows, duplicates = load_active_dataframe()
    df = filtered_dataframe(df, current_filters())
    s = build_analytics(df, original_rows, duplicates)
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=34, leftMargin=34, topMargin=35, bottomMargin=35)
    styles = getSampleStyleSheet()
    story = [Paragraph("Sales Data Analysis Report", styles["Title"]),
             Paragraph("SalesLens | Python Data Analysis Application", styles["Normal"]),
             Spacer(1, 12), Paragraph("1. Executive summary", styles["Heading2"])]
    overview = [["Metric","Value"],
        ["Dataset", session.get("dataset_name", "Sample sales dataset")],
        ["Rows after filters and cleaning", str(s["rows"])],
        ["Duplicate rows removed", str(s["duplicates_removed"])],
        ["Unique orders", str(s["orders"])], ["Units sold", f'{s["units"]:,.2f}'],
        ["Total revenue", f'₹{s["revenue"]:,.2f}'],
        ["Average order value", f'₹{s["average_order_value"]:,.2f}']]
    t = Table(overview, colWidths=[230,270])
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#172554")),
        ("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.4,colors.HexColor("#CBD5E1")),
        ("PADDING",(0,0),(-1,-1),6),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F1F5F9")])]))
    story += [t, Spacer(1,10), Paragraph("2. Key insights", styles["Heading2"])]
    story += [Paragraph("• " + x, styles["BodyText"]) for x in s["insights"]]
    story += [Spacer(1,8), Paragraph("3. Revenue breakdown", styles["Heading2"])]
    if s["products"]:
        rows = [["Product","Revenue"]] + [[k,f"₹{v:,.2f}"] for k,v in s["products"].items()]
        pt = Table(rows, colWidths=[250,250])
        pt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#0F766E")),
            ("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.4,colors.HexColor("#CBD5E1")),
            ("PADDING",(0,0),(-1,-1),5)]))
        story.append(pt)
    # Create a chart image for the report when product revenue is available.
    if s["products"]:
        fig, ax = plt.subplots(figsize=(7,2.8))
        names, values = list(s["products"].keys()), list(s["products"].values())
        ax.bar(names, values, color="#5575f8")
        ax.set_title("Revenue by Product")
        ax.set_ylabel("Revenue")
        ax.tick_params(axis="x", rotation=25, labelsize=8)
        fig.tight_layout()
        chart_buf = BytesIO()
        fig.savefig(chart_buf, format="png", dpi=130)
        plt.close(fig)
        chart_buf.seek(0)
        story += [Spacer(1,10), RLImage(chart_buf, width=490, height=195)]
    story += [Spacer(1,10), Paragraph("4. Data preparation", styles["Heading2"]),
        Paragraph("The application normalizes common column names, trims text fields, fills missing text labels, converts dates and numeric fields, handles invalid numeric values, derives Revenue when Quantity and Unit_Price are available, and removes duplicate rows.", styles["BodyText"]),
        Spacer(1,8), Paragraph("Fields analysed: " + ", ".join(map(str,df.columns)), styles["BodyText"]),
        Spacer(1,12), Paragraph("Generated by SalesLens. Results depend on the dataset provided and the active filters.", styles["Italic"])]
    doc.build(story)
    buffer.seek(0)
    return send_file(buffer, mimetype="application/pdf", as_attachment=True, download_name="sales_analysis_report.pdf")


@app.route("/health")
def health():
    return {"status":"ok", "application":"SalesLens"}


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
