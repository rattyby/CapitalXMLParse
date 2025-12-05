import gspread
import os
import re
import xml.etree.ElementTree as ET

from collections import defaultdict
from datetime import datetime, timedelta
from google.oauth2.service_account import Credentials

from config import SPREADSHEET_ID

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


def parse_file_date_range(filename):
    '''
    Парсим дату из имени xml-файла
    :param filename: имя xml-файла
    :return: дата
    '''
    m = re.search(r'\((\d{2}\.\d{2}\.\d{2})-(\d{2}\.\d{2}\.\d{2})\)\.xml$', filename)
    if not m:
        raise ValueError(f'Имя файла не соответствует формату: {filename}')
    date_from = datetime.strptime(m.group(1), '%d.%m.%y').date()
    return date_from


def check_date_continuity(ws_hist, date_from):
    '''
    Проверяем непрерывность дат
    :param ws_hist:
    :param date_from:
    :return True/False:
    '''
    last_val = ws_hist.acell('I1').value
    last_date = datetime.strptime(last_val, '%d.%m.%Y').date()
    expected = last_date + timedelta(days=1)

    if date_from != expected:
        return False
    return True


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
                'isin': isin.strip(),
                'instrument': name.strip(),
                'qty': qty,
                'cashflow': cashflow,
                'commission': -commission,
                'comment': comment.strip()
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
                'type': oper_type.strip(),
                'isin': isin,
                'instrument': instrument.strip(),
                'qty': 0,
                'cashflow': volume,
                'commission': 0,
                'comment': f'{comment.strip()}'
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
                'type': oper_type.strip(),
                'isin': isin.strip(),
                'instrument': name.strip(),
                'qty': qty,
                'cashflow': 0,
                'commission': 0,
                'comment': f'{comment.strip()}'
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


def build_table(root):
    rows = []
    rows.extend(parse_trades_finished(root))
    rows.extend(parse_money_moves(root))
    rows.extend(parse_transfers(root))
    rows.sort(key=lambda r: r['date'] or datetime.min)
    for r in rows:
        if len(r) != 8:
            print(f'ERROR Неверное количество значений ({len(r)}) в строке', r)
    return rows


def check_xml_parse(totals, rows):
    sum_trades, sum_coms = 0, 0
    for r in rows:
        if r['type'] in ('Сделка', 'НДФЛ') or (
            r['type'] == 'Перевод' and
            r['comment'].startswith(('{VO80050} полное погашение ', '{VO80050} Выкуп '))
        ):
            sum_trades += r['cashflow']
        if r['type'] == 'Сделка':
            sum_coms += r['commission']
        elif r['type'] in ('Комиссия', 'Возмещение'):
            sum_coms += r['cashflow']

    expected_trades = totals['trade_in_rub'] - totals['trade_out_rub']

    if abs(sum_trades - expected_trades) > 0.01:
        raise ValueError(
            f'Несходящиеся суммы сделок: таблица={sum_trades:.2f}, XML={expected_trades:.2f}'
        )
    if abs(sum_coms - totals['comm_rub']) > 0.01:
        raise ValueError(
            f'Несходящиеся комиссии: таблица={sum_coms:.2f}, XML={totals["comm_rub"]:.2f}'
        )


def check_cash_balance(totals):
    lhs = (
        totals['begin_rub']
        + totals['extra_in_rub']
        + totals['trade_in_rub']
        + totals['div_rub']
        + totals['coup_rub']
        + totals['extra_out_rub']
        - totals['trade_out_rub']
        + totals['comm_rub']
    )
    rhs = totals['end_rub']

    if abs(lhs - rhs) > 0.01:
        raise ValueError(
            f'Несходящийся денежный баланс: {lhs:.2f} != {rhs:.2f}'
        )


def calc_qty_from_table(table):
    qty = defaultdict(float)
    for row in table:
        isin = row.get('isin')
        qty_value = row.get('qty')
        if isin and qty_value is not None:
            qty[isin] += qty_value
    return qty


def parse_positions(root):
    """Refactor function to parse positions from XML."""
    pos = {}
    for p in root.findall('.//positions/position'):
        isin = (p.findtext('ISIN') or '').strip()
        if not isin:
            continue
        try:
            final_rest = float(p.findtext('real_rest')) - float(p.findtext('income_rest'))
            pos[isin] = final_rest
        except ValueError:
            pass
    return pos


def check_positions(table, root):
    qty_table = calc_qty_from_table(table)
    qty_xml = parse_positions(root)

    print("\n=== Контроль позиций ===")

    all_isins = set(qty_table.keys()) | set(qty_xml.keys())

    for isin in sorted(all_isins):
        table_qty = qty_table.get(isin)
        xml_qty = qty_xml.get(isin)

        if table_qty is None:
            print(f"🔰 Только в XML:   {isin} real_rest={xml_qty}")
        elif xml_qty is None:
            print(f"⚠️ Только в table: {isin} qty={table_qty}")
        elif abs(table_qty - xml_qty) > 1e-6:
            print(f"❌ {isin}: table={table_qty}, xml={xml_qty}")

def parse_money_moves_total(root):
    def get_value(node, code):
        if node is None:
            return 0.0
        for child in node:
            if child.findtext('p_code') == code:
                try:
                    return float(child.findtext('value'))
                except:
                    return 0.0
        return 0.0

    totals = {}
    totals['begin_rub']   = get_value(root.find('.//money_moves_total/begin_real_rest_total'), 'money')
    totals['end_rub']   = get_value(root.find('.//money_moves_total/end_real_rest_total'), 'money')
    totals['extra_in_rub']  = get_value(root.find('.//money_moves_total/extra_transfer_in_total'), 'RUB')
    totals['extra_in_usd']  = get_value(root.find('.//money_moves_total/extra_transfer_in_total'), 'USD')
    totals['extra_out_rub'] = get_value(root.find('.//money_moves_total/extra_transfer_out_total'), 'RUB')
    totals['extra_out_usd'] = get_value(root.find('.//money_moves_total/extra_transfer_out_total'), 'USD')
    totals['trade_in_rub']  = get_value(root.find('.//money_moves_total/trade_transfer_in_total'), 'RUB')
    totals['trade_out_rub'] = get_value(root.find('.//money_moves_total/trade_transfer_out_total'), 'RUB')
    totals['div_rub']   = get_value(root.find('.//money_moves_total/dividend_total'), 'RUB')
    totals['div_usd']   = get_value(root.find('.//money_moves_total/dividend_total'), 'USD')
    totals['coup_rub']  = get_value(root.find('.//money_moves_total/coupon_total'), 'RUB')
    totals['comm_rub']  = get_value(root.find('.//money_moves_total/comission_total'), 'RUB')

    check_cash_balance(totals)
    return totals


def write_rub_end(sheet, value):
    colA = sheet.get_values('A1:A5')
    for i in range(len(colA)):
        if colA[i][0] == 'Мосбиржа':
            block_addr = sheet.get_values(f'C{i + 1}')
            if '_' in block_addr[0][0]:
                cell, length = block_addr[0][0].split('_')
            break
    if not block_addr or not length or not cell:
        raise ValueError('Не удалось определить адрес блока "Мосбиржа"')
    start_row = int(cell[1:])
    end_row = start_row + int(length) - 1
    col_moex = sheet.get_values(f'A{start_row}:A{end_row}')
    for i in range(len(col_moex)):
        if col_moex[i][0] == 'Валюта':
            sheet.update_acell(f'B{start_row + i}', fmt_number(value))
            return
    raise ValueError('Не удалось найти ячейку "Валюта" в блоке "Мосбиржа"')


def clean_cell(val):
    if val is None:
        return ''
    val = str(val)
    val = val.replace('\n', '').replace('\r', '').replace('\t', ' ').replace('\uFEFF', '').replace('\u200B', '').replace('\u200C', '')
    val = val.replace('"', '«').replace('\u200D', '').replace('\u2060', '').replace('\u00A0', ' ').replace('\u202F', ' ')
    val = val.replace('\u2028', ' ').replace('\u2029', ' ').replace('\u0000', '')
    if val.startswith(('=', '+', '-', '@')):
        val = "'" + val
    return val


def append_rows(ws_hist, rows):
    '''
    Добавляем строки в книгу.
    :param ws_hist: таблица
    :param rows: строки
    :return:
    '''
    # находим первую пустую строку
    last_row = len(ws_hist.get_all_values())
    start_row = last_row + 1

    values = []
    for r in rows:
        values.append([
            (r['date'].date() - datetime(1899, 12, 30).date()).days if r['date'] else '',
            clean_cell(r['type']),
            clean_cell(r['isin']),
            clean_cell(r['instrument']),
            r['qty'] if r['qty'] is not None else '',
            r['cashflow'] if r['cashflow'] is not None else '',
            r['commission'] if r['commission'] is not None else '',
            clean_cell(r['comment'])
        ])

    end_row = start_row + len(values) - 1
    ws_hist.update(range_name=f'A{start_row}:H{end_row}', values=values)

    # -----------------------------
    # ПРОВЕРКА: читаем обратно и сравниваем
    # -----------------------------
    written = ws_hist.get_values(f'A{start_row}:H{end_row}')

    print('\n=== Проверка записи в Google Sheets ===')
    for i, (src, dst) in enumerate(zip(values, written), start=start_row):
        # src — список значений, которые мы отправили
        # dst — список значений, которые реально записались

        # сравниваем поэлементно
        for col_idx, (s, d) in enumerate(zip(src, dst)):
            # Приводим всё к строкам для корректного сравнения
            s_str = '' if s is None else str(s)
            d_str = '' if d is None else str(d)

            if col_idx == 2 and s_str != d_str:
                print(
                    f'Строка {i}: '
                    f'ОТПРАВЛЕНО="{s_str}" | ПОЛУЧЕНО="{d_str}"'
                )

    print('=== Проверка завершена ===\n')


if __name__ == '__main__':
    # Авторизация через service account.
    SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_file("credentials.json", scopes=SCOPES)
    gc = gspread.authorize(creds)

    # Открываем книгу по ID
    sh = gc.open_by_key(SPREADSHEET_ID)
    ws_rub = sh.worksheet('RUB')
    ws_hist = sh.worksheet('MOEX Hist')

    # ищем XML файл в текущей папке
    files = [f for f in os.listdir('.') if f.endswith('.xml')]
    if not files:
        raise FileNotFoundError('XML файл не найден в текущей папке')
    if len(files) > 1:
        raise ValueError('В текущей папке несколько XML файлов')
    filename = files[0]

    # Парсим дату начала периода из имени xml-файла.
    date_from = parse_file_date_range(filename)

    # Проверяем непрерывность дат.
    if not check_date_continuity(ws_hist, date_from):
        raise ValueError('Файл должен начинаться сразу после предыдущего!')

    # Читаем XML.
    tree = ET.parse(filename)
    root = tree.getroot()
    # Собираем данные.
    table = build_table(root)
    totals = parse_money_moves_total(root)

    # Проверяем.
    check_xml_parse(totals, table)
    check_positions(table, root)

    # Добавляем строки в книгу.
    append_rows(ws_hist, table)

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

    # Запись в книгу
    div_rub = ws_hist.acell('I3').value
    if div_rub is not None:
        div_rub = float(div_rub.replace(',', '.'))
    ws_hist.update_acell('I3', round(div_rub + totals['div_rub'], 2))  # Дивиденды RUB
    div_usd = ws_hist.acell('I4').value
    if div_usd is not None:
        div_usd = float(div_usd.replace(',', '.'))
    ws_hist.update_acell('I4', round(div_usd + totals['div_usd'], 2))  # Дивиденды USD
    coup = ws_hist.acell('I5').value
    if coup is not None:
        coup = float(coup.replace(',', '.'))
    ws_hist.update_acell('I5', round(coup + totals['coup_rub'], 2))  # Купоны
    comm = ws_hist.acell('I6').value
    if comm is not None:
        comm = float(comm.replace(',', '.'))
    ws_hist.update_acell('I6', round(comm + totals['comm_rub'], 2))  # Комиссии
    write_rub_end(ws_rub, totals['end_rub'])
