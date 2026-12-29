import csv
import io
import json
from html import escape


def export_json(result: dict) -> bytes:
    return json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")


def export_csv(result: dict) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["tipo", "nome", "ticker", "settore", "punteggio", "confidenza", "modalita", "data_dati"])
    for sector in result.get("sectors", []):
        writer.writerow(["settore", sector["name"], "", sector["name"], sector["score"], sector["confidence"], result["mode"], result["as_of"]])
    for stock in result.get("stocks", []):
        writer.writerow(["titolo", stock["company"], stock["ticker"], stock["sector_id"], stock["score"], stock["confidence"], result["mode"], stock["price_date"]])
    return output.getvalue().encode("utf-8-sig")


def export_html(result: dict) -> bytes:
    inflation = result.get("macro", {}).get("inflation_analysis", {})
    gold = result.get("macro", {}).get("gold_analysis", {})
    sector_rows = "".join(
        f"<tr><td>{escape(item['name'])}</td><td>{item['score']:.1f}</td><td>{item['confidence']:.0%}</td><td>{escape(', '.join(item['drivers']))}</td></tr>"
        for item in result.get("sectors", [])
    )
    stock_rows = "".join(
        f"<tr><td>{escape(item['company'])}</td><td>{escape(item['ticker'])}</td><td>{item['score']:.1f}</td><td>{escape(item['thesis'])}</td></tr>"
        for item in result.get("stocks", [])
    )
    inflation_html = (
        f"<p><strong>{escape(str(inflation.get('classification', 'Evidenza insufficiente')))}</strong> — "
        f"{escape(str(inflation.get('explanation', '')))}</p>"
        f"<p><b>Breve:</b> {escape(str(inflation.get('short_term', 'n.d.')))}<br>"
        f"<b>Medio:</b> {escape(str(inflation.get('medium_term', 'n.d.')))}</p>"
    )
    gold_html = (
        f"<p><strong>{escape(str(gold.get('trend', 'Evidenza insufficiente')))}</strong> — "
        f"{escape(str(gold.get('current_eur_oz', 'n.d.')))} EUR/oncia, "
        f"{escape(str(gold.get('current_usd_oz', 'n.d.')))} USD/oncia</p>"
        f"<p><b>Breve:</b> {escape(str(gold.get('short_term', 'n.d.')))}<br>"
        f"<b>Medio:</b> {escape(str(gold.get('medium_term', 'n.d.')))}</p>"
    )
    html = f"""<!doctype html><html lang='it'><head><meta charset='utf-8'><title>Macro Sector &amp; Stock Analyzer</title>
    <style>body{{font:15px system-ui;max-width:1100px;margin:40px auto;color:#17202a}}table{{width:100%;border-collapse:collapse;margin:18px 0}}th,td{{padding:9px;border:1px solid #ccd3da;text-align:left}}.demo{{background:#fff3cd;padding:12px;border:1px solid #e0b84f}}small{{color:#5d6872}}</style></head><body>
    <h1>Macro Sector &amp; Stock Analyzer</h1><p class='demo'>{escape(result['data_label'])}</p>
    <p>Generato: {escape(result['generated_at'])} · Dati al: {escape(result['as_of'])} · Algoritmo: {escape(result['algorithm_version'])}</p>
    <h2>Regime macro</h2><p>{escape(result.get('macro', {}).get('regime', 'Evidenza insufficiente'))}</p>
    <h2>Inflazione area euro</h2>{inflation_html}
    <h2>Oro</h2>{gold_html}
    <h2>Ranking settoriale</h2><table><thead><tr><th>Settore</th><th>Score</th><th>Confidenza</th><th>Driver</th></tr></thead><tbody>{sector_rows}</tbody></table>
    <h2>Shortlist</h2><table><thead><tr><th>Azienda</th><th>Ticker</th><th>Score</th><th>Tesi</th></tr></thead><tbody>{stock_rows}</tbody></table>
    <h2>Limiti</h2><p>{escape(result['disclaimer'])}</p><p><small>Questo report conserva la distinzione demo/live dell'analisi.</small></p></body></html>"""
    return html.encode("utf-8")
