# SalesLens — Python Data Analysis Web Application

SalesLens is an academic Python data-analysis application built with Flask, Pandas and NumPy. It combines the submitted learning notebook with a browser-based analytics dashboard.

## Features
- Upload CSV files (up to 10 MB) or import records from a public JSON REST API.
- Normalize common column names, clean text and numeric values, parse dates and remove duplicate rows.
- Derive revenue from quantity × unit price when possible.
- Filter analysis by city, category, product and date range.
- KPI cards: revenue, unique orders, units sold and average order value.
- Charts: product revenue, city revenue, category mix and monthly revenue trend.
- Numeric correlation analysis and automatically generated observations.
- Preview the cleaned dataset.
- Export filtered cleaned data as CSV or Excel.
- Generate a PDF report containing summary metrics, observations, a product revenue table and a chart.
- Includes the original `Python_Data_Analysis_Complete_Notes.ipynb` and sample CSV.

## Tech stack
Python 3.10+, Flask, Pandas, NumPy, Requests, Matplotlib, ReportLab, OpenPyXL and Chart.js.

## Project structure
```text
Python-Data-Analysis-Web-App/
├── app.py
├── templates/
│   └── index.html
├── data/
│   └── sample_sales_data.csv
├── reports/
├── Python_Data_Analysis_Complete_Notes.ipynb
├── requirements.txt
├── .gitignore
└── README.md
```

## Run locally
macOS / Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Windows:
```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000.

## CSV columns
The sample dataset contains:
`Order_ID, Date, Product, Category, City, Quantity, Unit_Price, Revenue`

Common alternative headers such as `Order ID`, `Order Date`, `Product Name`, `Qty`, `Unit Price`, `Sales` and `Amount` are normalized. When Revenue is absent and Quantity and Unit_Price exist, revenue is calculated.

## REST API import
Use the REST API import field with a public endpoint that returns JSON as a list of objects, or an object containing a list under `data`, `results`, `items` or `records`. The app normalizes JSON records into a tabular dataset. Example test endpoint:
`https://jsonplaceholder.typicode.com/users`
This endpoint is useful for testing API ingestion; it is not a sales dataset, so sales-specific KPIs will only be meaningful when the API returns suitable sales fields.

For safety, API imports accept public HTTP(S) hosts only, reject private/local network destinations, use timeouts and cap response size and row count.

## Export and report
Use the dashboard export links to download the currently filtered dataset as CSV or Excel, or to generate a PDF report. Reports are created on demand; no sample report is committed because report values depend on the selected dataset and filters.

## Academic / deployment notes
- The application is intended as a local academic demonstration, not a production-ready multi-user service.
- Uploaded CSV/API datasets are stored locally under `data/`; do not upload private or personal data to a public repository.
- Before deployment, set a strong random Flask `SECRET_KEY`, turn off debug mode, add authentication and configure secure storage.
- Chart.js and web fonts load from CDNs, so an internet connection is needed for those front-end assets.
- The original notebook is included as a separate practical-learning deliverable.
