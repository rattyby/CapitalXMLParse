import xml.etree.ElementTree as ET
from datetime import datetime


def parse_date(text):
    if not text:
        return None
    date = None
    # пробуем несколько форматов
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f',
                '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S.%f',
                '%Y-%m-%d %H:%M:%S',
                '%d.%m.%Y'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # если ничего не подошло — пробуем fromisoformat (он иногда гибче)
    try:
        return datetime.fromisoformat(text)
    except Exception:
        return None


def fmt_number(value):
    if value is None:
        return ''
    if isinstance(value, (int, float)):
        # убираем лишние нули после запятой
        s = f'{value:.6f}'.rstrip('0').rstrip('.')
        return s.replace('.', ',')
    return str(value)


def parse_trades_finished(root):
    rows = []
    for trade in root.findall('.//trades_finished/trade'):
        try:
            date = parse_date(trade.findtext('db_time'))
            isin = trade.findtext('isin_reg')
            name = trade.findtext('p_name')
            qty = float(trade.findtext('qty') or 0)
            summ_trade = float(trade.findtext('summ_trade') or 0)
            commission = float(trade.findtext('bank_tax') or 0)

            cashflow = summ_trade * (1 if qty < 0 else -1)

            # Собираем комментарий
            trade_comment = trade.findtext('comment') or ''
            trade_no = trade.findtext('trade_no') or ''
            if trade_comment:
                comment = f'{trade_comment}'
            else:
                comment = f'trade_no={trade_no}'

            rows.append({
                'date': date,
                'type': 'Сделка',
                'isin': isin,
                'instrument': name,
                'qty': qty,
                'cashflow': cashflow,
                'commission': -commission,
                'comment': comment
            })
        except Exception as e:
            rows.append({
                'date': datetime(1970, 1, 1),
                'type': 'trade_error',
                'isin': None,
                'instrument': None,
                'qty': None,
                'cashflow': None,
                'commission': None,
                'comment': f'Ошибка {e} | raw={ET.tostring(trade, encoding="unicode")}'
            })
    return rows


def parse_money_moves(root):
    rows = []
    for mm in root.findall('.//money_moves/money_move'):
        skip_types = {'Расчеты по сделке', 'НКД по сделке', 'Комиссия по сделке'}
        try:
            oper_type = mm.findtext('oper_type') or ''
            if oper_type in skip_types:
                continue
            date = parse_date(mm.findtext('settlement_date'))
            volume = float(mm.findtext('volume') or 0)
            isin = None  # здесь нет ISIN, только валюта
            instrument = mm.findtext('p_code')  # RUB, USD и т.п.
            comment = mm.findtext('comment') or ''

            rows.append({
                'date': date,
                'type': oper_type,
                'isin': isin,
                'instrument': instrument,
                'qty': 0,
                'cashflow': volume,
                'commission': 0,
                'comment': f'{comment}'
            })
        except Exception as e:
            rows.append({
                'date': datetime(1970, 1, 1),
                'type': 'money_move_error',
                'isin': None,
                'instrument': None,
                'qty': None,
                'cashflow': None,
                'commission': None,
                'comment': f'Ошибка {e} | raw={ET.tostring(mm, encoding="unicode")}'
            })
    return rows


def parse_transfers(root):
    rows = []
    for tr in root.findall('.//transfers/transfer'):
        try:
            date = parse_date(tr.findtext('settlement_date'))
            isin = tr.findtext('ISIN')
            name = tr.findtext('p_name')
            qty = float(tr.findtext('qty') or 0)
            oper_type = tr.findtext('oper_type') or ''
            comment = tr.findtext('comment') or ''

            rows.append({
                'date': date,
                'type': oper_type,
                'isin': isin,
                'instrument': name,
                'qty': qty,
                'cashflow': 0,
                'commission': 0,
                'comment': f'{comment}'
            })
        except Exception as e:
            rows.append({
                'date': datetime(1970, 1, 1),
                'type': 'transfer_error',
                'isin': None,
                'instrument': None,
                'qty': None,
                'cashflow': None,
                'commission': None,
                'comment': f'Ошибка {e} | raw={ET.tostring(tr, encoding="unicode")}'
            })
    return rows


def build_table(xml_file):
    tree = ET.parse(xml_file)
    root = tree.getroot()

    rows = []
    rows.extend(parse_trades_finished(root))
    rows.extend(parse_money_moves(root))
    rows.extend(parse_transfers(root))
    rows.sort(key=lambda r: r['date'] or datetime.min)
    return rows


if __name__ == '__main__':
    # здесь указываешь путь к XML
    filename = 'Брокерский+108522+(26.03.18-23.10.25).xml'
    table = build_table(filename)

    COLUMNS = ['date', 'type', 'isin', 'instrument', 'qty', 'cashflow', 'commission', 'comment']
    # для проверки сложим все в csv-подобном формате
    with open('out.csv', 'w', encoding='utf-8-sig') as f:
        f.write(';'.join(COLUMNS) + '\n')
        for row in table:
            values = []
            for col in COLUMNS:
                val = row.get(col, '')
                if col in ('isin', 'qty', 'cashflow', 'commission'):
                    val = fmt_number(val)
                if col == 'date' and isinstance(val, datetime):
                    val = val.strftime('%d.%m.%Y')
                values.append(val)
            f.write(';'.join(values) + '\n')
