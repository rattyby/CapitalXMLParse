import xml.etree.ElementTree as ET
from datetime import datetime


def parse_trades_finished(root):
    rows = []
    for trade in root.findall(".//trades_finished/trade"):
        date = trade.findtext("settlement_time")
        isin = trade.findtext("isin_reg")
        name = trade.findtext("p_name")
        qty = float(trade.findtext("qty") or 0)
        summ_trade = float(trade.findtext("summ_trade") or 0)
        summ_nkd = float(trade.findtext("summ_nkd") or 0)
        commission = float(trade.findtext("bank_tax") or 0)

        cashflow = (summ_trade + summ_nkd) * (1 if qty < 0 else -1)

        rows.append({
            "date": datetime.fromisoformat(date),
            "type": "trade",
            "isin": isin,
            "instrument": name,
            "qty": qty,
            "cashflow": cashflow,
            "commission": -commission,
            "comment": f"trade_no={trade.findtext('trade_no')}"
        })
    return rows


def build_table(xml_file):
    tree = ET.parse(xml_file)
    root = tree.getroot()

    rows = []
    rows.extend(parse_trades_finished(root))
    rows.sort(key=lambda r: r["date"])
    return rows


if __name__ == "__main__":
    # здесь указываешь путь к XML
    filename = "Брокерский+108522+(26.03.18-23.10.25).xml"
    table = build_table(filename)

    # для проверки сложим все в csv-подобном формате
    with open("out.csv", "w") as f:
        for row in table:
            f.write(f"{row['date']},{row['type']},{row['isin']},{row['instrument']},{row['qty']},{row['cashflow']},{row['commission']},{row['comment']}\n")
