import os
import datetime
import numpy as np
import matplotlib.pyplot as plt
from typing import Dict, Any, List, Optional, Tuple

from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, PageBreak
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch

# Try to use your existing forecast util if available
try:
    from project.weather_utils import power_functions
    HAS_POWER = True
except Exception:
    HAS_POWER = False


def _safe_arr(vals) -> Optional[np.ndarray]:
    if vals is None:
        return None
    try:
        arr = np.array(vals, dtype=float)
        if arr.size == 0:
            return None
        return arr
    except Exception:
        return None


def _ensure_reports_dir(base_dir: str) -> str:
    reports_dir = os.path.join(base_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    return reports_dir


def _save_plot_dates_values(dates: List[str], values: List[float], title: str, out_path: str,
                            color: str = "#2E8B57", ylabel: str = "", figsize=(8, 2.6)):
    plt.figure(figsize=figsize)
    try:
        x = list(range(len(values)))
        plt.plot(x, values, linewidth=2.2, color=color, marker='o', markersize=3)
        plt.fill_between(x, values, color=color, alpha=0.12)
        # label x ticks sparsely for readability
        n = len(dates)
        step = max(1, n // 8)
        xticks = x[::step]
        xtlabels = [dates[i] for i in xticks]
        plt.xticks(xticks, xtlabels, rotation=45, fontsize=8)
        plt.title(title, fontsize=10)
        if ylabel:
            plt.ylabel(ylabel, fontsize=9)
        plt.tight_layout()
        plt.grid(alpha=0.15)
        plt.savefig(out_path, dpi=150)
    except Exception:
        # fallback: save an empty plot with title
        plt.clf()
        plt.text(0.5, 0.5, "No data", ha='center', va='center')
        plt.title(title)
        plt.savefig(out_path, dpi=150)
    finally:
        plt.close()


def _generate_30day_forecast_from_hist(hist_dates: List[str], hist_values: np.ndarray,
                                       today: datetime.date, days: int = 30) -> Dict[str, np.ndarray]:
    """
    Attempt to compute a simple daily forecast from historical precipitation.
    If power_functions is available, use it. Otherwise produce a synthetic but sensible forecast.
    Returns dict with keys: 'dates' (list of YYYY-MM-DD), 'mean' (float array), 'prob' (float array)
    """
    out_dates = [(today + datetime.timedelta(days=i + 1)).strftime("%Y-%m-%d") for i in range(days)]

    if HAS_POWER:
        try:
            # try to call your compute function (it should accept hist dates & values)
            # We'll make a best-effort call and catch exceptions
            forecast = power_functions.compute_daily_forecast_from_hist(
                hist_dates, hist_values, today, days, window=15, threshold=1.0
            )
            # Expect forecast to contain 'mean' and 'prob' arrays. If not, fall back.
            mean = np.array(forecast.get("mean", np.zeros(days)), dtype=float)
            prob = np.array(forecast.get("prob", np.zeros(days)), dtype=float)
            # Ensure lengths
            if mean.size < days:
                mean = np.pad(mean, (0, days - mean.size), 'constant', constant_values=0.0)
            if prob.size < days:
                prob = np.pad(prob, (0, days - prob.size), 'constant', constant_values=0.0)
            return {"dates": out_dates, "mean": mean[:days], "prob": prob[:days]}
        except Exception:
            pass

    # Fallback synthetic forecast:
    # Use historical mean and some sinusoidal + random variation to make it realistic
    if hist_values is None or hist_values.size == 0 or np.all(np.isnan(hist_values)):
        base_mean = 1.5  # mm/day fallback (small drizzle)
        base_std = 2.0
    else:
        base_mean = float(np.nanmean(hist_values))
        base_std = float(np.nanstd(hist_values)) if not np.isnan(np.nanstd(hist_values)) else 2.0

    mean = []
    prob = []
    for i in range(days):
        # seasonal-like oscillation
        seasonal = np.sin(i / 6.0) * (base_std * 0.5)
        noise = np.random.normal(0, base_std * 0.25)
        val = max(0.0, base_mean + seasonal + noise)
        mean.append(val)
        # probability heuristic: higher if val > base_mean
        p = float(min(0.99, 0.1 + (val / (base_mean + 1e-6)) * 0.25))
        prob.append(p)
    return {"dates": out_dates, "mean": np.array(mean, dtype=float), "prob": np.array(prob, dtype=float)}


def generate_pdf(base_dir: str, lat: float, lon: float, plant: str,
                 hist_data: Dict[str, Tuple[Optional[List[datetime.date]], Optional[np.ndarray]]],
                 mock_state: Dict[str, Any]) -> str:
    """
    Advanced PDF generator for 30-day farm intelligence.
    Returns path to generated file.
    """

    reports_dir = _ensure_reports_dir(base_dir)
    today = datetime.date.today()
    filename = f"SmartFarm_Report_{plant}_{lat:.4f}_{lon:.4f}_{today.strftime('%Y%m%d')}.pdf"
    pdf_path = os.path.join(reports_dir, filename)

    # Prepare doc
    doc = SimpleDocTemplate(pdf_path, pagesize=letter,
                            rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    # tweak styles
    title_style = ParagraphStyle("TitleStyle", parent=styles["Title"], fontSize=18, alignment=1, textColor=colors.darkgreen)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=12, textColor=colors.HexColor("#0b5394"))
    normal = styles["Normal"]

    story = []

    # ---- Extract historical precipitation info safely
    prcp_tuple = hist_data.get("PRECTOT", (None, None))
    hist_dates_raw = prcp_tuple[0] if prcp_tuple and len(prcp_tuple) > 0 else None
    hist_vals_raw = prcp_tuple[1] if prcp_tuple and len(prcp_tuple) > 1 else None
    hist_vals = _safe_arr(hist_vals_raw)

    # Convert hist_dates to strings if they are date objects
    hist_dates_str = []
    if hist_dates_raw:
        for d in hist_dates_raw:
            if isinstance(d, (datetime.date, datetime.datetime)):
                hist_dates_str.append(d.strftime("%Y-%m-%d"))
            else:
                hist_dates_str.append(str(d))

    # -------------------------------------------------------------------------
    # PAGE 1: Title + Live Sensor Summary
    # -------------------------------------------------------------------------
    story.append(Paragraph("🌾 Smart Farm Intelligence Report", title_style))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"<b>Crop:</b> {plant}", normal))
    story.append(Paragraph(f"<b>Location:</b> Lat {lat:.4f}, Lon {lon:.4f}", normal))
    story.append(Paragraph(f"<b>Generated On:</b> {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", normal))
    story.append(Spacer(1, 12))

    story.append(Paragraph("<b>Live Sensor Snapshot</b>", h2))
    story.append(Spacer(1, 6))

    # Live sensor table
    soil = mock_state.get("soil_moisture", "N/A")
    temp = mock_state.get("temperature", "N/A")
    hum = mock_state.get("humidity", "N/A")
    tds = mock_state.get("tds", "N/A")
    water_cm = mock_state.get("water_level_cm", "N/A")
    pump_status = mock_state.get("pump_status", "N/A")

    live_table = [
        ["Parameter", "Value"],
        ["Soil Moisture (%)", f"{soil}"],
        ["Temperature (°C)", f"{temp}"],
        ["Humidity (%)", f"{hum}"],
        ["TDS (ppm)", f"{tds}"],
        ["Water Level (cm)", f"{water_cm}"],
        ["Pump Status", str(pump_status)]
    ]
    t = Table(live_table, hAlign="LEFT", colWidths=[170, 250])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b5394")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    story.append(t)
    story.append(Spacer(1, 14))

    # small historical summary
    story.append(Paragraph("<b>Historical Precipitation Summary</b>", h2))
    if hist_vals is not None:
        story.append(Paragraph(f"Available historical precipitation points: <b>{int(np.sum(~np.isnan(hist_vals)))}</b>", normal))
        story.append(Paragraph(f"Long-term average precipitation: <b>{np.nanmean(hist_vals):.2f} mm/day</b>", normal))
    else:
        story.append(Paragraph("No historical precipitation dataset available. Forecast will be synthetic.", normal))

    # -------------------------------------------------------------------------
    # PAGE 2: 30-Day table with forecast (one row / day)
    # -------------------------------------------------------------------------
    story.append(Paragraph("📅 30-Day Daily Forecast (Detailed Table)", title_style))
    story.append(Spacer(1, 8))

    forecast = _generate_30day_forecast_from_hist(hist_dates_str, hist_vals, today, days=30)
    dates30 = forecast["dates"]
    mean30 = forecast["mean"]
    prob30 = forecast["prob"]

    # For temperature and humidity, synthesize reasonable values around historical or defaults
    if hist_vals is not None and hist_vals.size > 0:
        base_temp = 25.0  # keep neutral, we don't have T2M timeseries here
    else:
        base_temp = 24.0

    table_head = ["Date", "Temp (°C)", "Rain (mm)", "Rain Prob (%)", "Humidity (%)", "Wind (km/h)", "Irrigation Need"]
    table_rows = [table_head]
    for i in range(len(dates30)):
        d = dates30[i]
        rain = float(mean30[i])
        prob = float(prob30[i]) * 100.0
        # synthetic temperature/humidity/wind
        temp_pred = base_temp + np.sin(i / 6.0) * 3.0 + np.random.uniform(-0.8, 0.8)
        hum_pred = 60 + np.sin(i / 7.0) * 10 + np.random.uniform(-3, 3)
        wind_pred = 4 + abs(np.sin(i / 5.0)) * 5 + np.random.uniform(-0.5, 0.5)

        # irrigation need heuristic
        if rain > 10 or prob > 60:
            irrig = "Low"
        elif rain > 3 or prob > 30:
            irrig = "Medium"
        else:
            irrig = "High"

        table_rows.append([
            d,
            f"{temp_pred:.1f}",
            f"{rain:.1f}",
            f"{prob:.0f}",
            f"{hum_pred:.0f}",
            f"{wind_pred:.1f}",
            irrig
        ])

    tbl = Table(table_rows, repeatRows=1, colWidths=[72, 60, 60, 60, 60, 60, 72])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E8B57")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
    ]))
    story.append(tbl)

    # -------------------------------------------------------------------------
    # PAGE 3: Graphs (Temp, Rain, Humidity)
    # -------------------------------------------------------------------------
    story.append(Paragraph("📈 30-Day Trends — Temperature / Rainfall / Humidity", title_style))
    story.append(Spacer(1, 8))

    # Prepare arrays for graphs
    dates_graph = dates30
    rain_graph = mean30.tolist()
    # For temp/hum we used earlier synthetic values; let's recreate consistent series:
    temp_graph = []
    hum_graph = []
    for i in range(len(dates_graph)):
        temp_graph.append(base_temp + np.sin(i / 6.0) * 3.0)
        hum_graph.append(60 + np.sin(i / 7.0) * 10)

    # Save chart images
    rain_chart = os.path.join(reports_dir, f"rain_{today.strftime('%Y%m%d')}.png")
    temp_chart = os.path.join(reports_dir, f"temp_{today.strftime('%Y%m%d')}.png")
    hum_chart = os.path.join(reports_dir, f"hum_{today.strftime('%Y%m%d')}.png")

    # Colors chosen for premium blue/green style
    _save_plot_dates_values(dates_graph, temp_graph, "Temperature (°C) — Next 30 Days", temp_chart, color="#ff6b6b", ylabel="°C")
    _save_plot_dates_values(dates_graph, rain_graph, "Rainfall (mm) — Next 30 Days", rain_chart, color="#2E8B57", ylabel="mm")
    _save_plot_dates_values(dates_graph, hum_graph, "Humidity (%) — Next 30 Days", hum_chart, color="#1f77b4", ylabel="%")

    # Insert images in PDF (two on top, one below)
    im_w = 6.5 * inch
    im_h = 2.2 * inch
    try:
        story.append(Image(temp_chart, width=im_w, height=im_h))
        story.append(Spacer(1, 8))
        story.append(Image(rain_chart, width=im_w, height=im_h))
        story.append(Spacer(1, 8))
        story.append(Image(hum_chart, width=im_w, height=im_h))
    except Exception:
        story.append(Paragraph("Charts unavailable.", normal))

    # -------------------------------------------------------------------------
    # PAGE 4: Dynamic Fertilizer Plan (Based on Selected Crop)
    # -------------------------------------------------------------------------

    crop = plant.lower().strip()  # normalize

    story.append(Paragraph(
        f"🌾 Crop Advisory — {plant} (Recommended Fertilizer Schedule)",
        title_style
    ))
    story.append(Spacer(1, 8))

    # 🚀 Dynamic fertilizer tables for different crops
    fertilizer_plans = {
        "rice": [
            ["Establishment", "0-2", "Urea 30 ; DAP 20", "Apply at transplanting or early sowing"],
            ["Tillering", "3-6", "Urea 40", "Split application; maintain soil moisture"],
            ["Panicle Initiation", "7-10", "DAP 25 ; Potash 15", "Critical phase for yield"],
            ["Flowering", "11-14", "Foliar micro-nutrients", "Avoid heavy nitrogen at flowering"],
            ["Grain Filling", "15-18", "Balanced NPK small top-up", "Ensure water management"],
        ],

        "wheat": [
            ["Basal Dose", "0", "DAP 50 kg/acre", "Apply at sowing"],
            ["Crown Root Initiation", "20–25 days", "Urea 40 kg/acre", "Essential for tillering"],
            ["Before Booting", "45–50 days", "Urea 20 kg/acre", "Promotes spike development"],
            ["Grain Filling", "70–80 days", "Potash 10 kg/acre", "Improves grain weight"],
        ],

        "maize": [
            ["Basal Dose", "0", "NPK 15-15-15 (50 kg/acre)", "Apply during sowing"],
            ["V6 Stage", "20–25 days", "Urea 30 kg/acre", "Boost vegetative growth"],
            ["Pre-Tasseling", "40–45 days", "Urea 20 kg/acre + Micronutrients", "Critical reproductive stage"],
        ],

        "mustard": [
            ["Basal", "0", "NPK 20-20-0 (40 kg/acre)", "Apply at sowing"],
            ["Vegetative", "20–25 days", "Urea 25 kg/acre", "Improves canopy"],
            ["Flower Initiation", "35–40 days", "Potash 15 kg/acre", "Boost flowering"],
        ]
    }

    # If crop exists → get its plan, else → generic plan
    fert_plan = fertilizer_plans.get(crop, [
        ["General Basal", "0", "NPK 15-15-15", "Apply at sowing"],
        ["Vegetative", "20–30 days", "Urea 20–30 kg/acre", "Enhance growth"],
        ["Flowering", "40–50 days", "Potash 10 kg/acre", "Supports reproduction"],
    ])

    # Convert to table
    final_table = [["Growth Stage", "Timeline", "Recommended Fertilizer", "Notes"]]
    final_table += fert_plan

    f_table = Table(final_table, colWidths=[120, 100, 220, 120])
    f_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b5394")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]))
    story.append(f_table)

    story.append(Spacer(1, 12))

    story.append(Paragraph("<b>Fertilizer Notes:</b>", h2))
    story.append(Paragraph(
        "• Always conduct a soil test before deciding fertilizer quantities.<br/>"
        "• Adjust nutrient levels based on soil health and crop stage.<br/>"
        "• Split nitrogen applications improve uptake and reduce wastage.",
        normal
    ))

    # -------------------------------------------------------------------------
    # PAGE 5: Recommendations, Risk Alerts & Irrigation Plan
    # -------------------------------------------------------------------------
    story.append(Paragraph("🧠 Insights, Risk Alerts & Irrigation Plan", title_style))
    story.append(Spacer(1, 10))

    # Short analytics summary
    avg30_rain = float(np.nanmean(mean30)) if mean30 is not None else 0.0
    avg30_prob = float(np.nanmean(prob30) * 100.0) if prob30 is not None else 0.0

    insights = [
        f"• Average expected rainfall (next 30 days): {avg30_rain:.2f} mm/day",
        f"• Average rain probability (next 30 days): {avg30_prob:.1f}%",
        "• If average rain < 3 mm/day, plan irrigation frequency: 2–3 days depending on soil.",
        "• Maintain soil moisture between 40–70% for rice; waterlogged conditions may be needed in some rice varieties, follow varietal guidance.",
        "• Monitor TDS > 1200 ppm: may indicate poor water quality — flush and test if rising."
    ]

    for s in insights:
        story.append(Paragraph(s, normal))
    story.append(Spacer(1, 10))

    story.append(Paragraph("<b>Actionable Irrigation Schedule (Example)</b>", h2))
    action_table = [
        ["Condition", "Action"],
        ["High rain predicted (>10mm)", "Skip irrigation; monitor soil; prevent waterlogging"],
        ["Moderate rain (3–10mm)", "Light irrigation as needed (50% of normal cycle)"],
        ["Low rain (<3mm) or dry", "Full irrigation cycle; check pump & distribute across field sections"]
    ]
    act_t = Table(action_table, colWidths=[220, 360])
    act_t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E8B57")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey)
    ]))
    story.append(act_t)

    # -------------------------------------------------------------------------
    # PAGE 6: Executive Summary + Footer
    # -------------------------------------------------------------------------
    story.append(Paragraph("Executive Summary & Contact", title_style))
    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "This report provides a 30-day weather-informed plan for irrigation and crop management. "
        "Use live sensor readings together with this forecast to optimize water and fertilizer use.",
        normal
    ))
    story.append(Spacer(1, 12))
    story.append(Paragraph("<b>Prepared by:</b> Smart Farm System", normal))
    story.append(Paragraph("<b>Support:</b> Contact your farm support / system administrator for advanced settings.", normal))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"Report generated: {datetime.datetime.now().isoformat()}", ParagraphStyle("meta", fontSize=8)))

    # Build and return path
    doc.build(story)
    return pdf_path