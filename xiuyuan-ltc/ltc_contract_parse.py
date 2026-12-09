# -*- coding: utf-8 -*-
"""
合同自动识别 —— 纯本地，不联网
支持：PDF（文字版 / 扫描件）/ Word(.docx) / 图片（拍照、扫描）/ Excel

输出字段对应 contracts 表：
  contract_no / name / customer_name / amount / currency / tax_rate / tax_amt /
  total_amt / sign_date / incoterm / pay_term / credit_days / pay_due
"""
import os, re

MAX_TEXT = 20000


# ============ 文本提取（复用 ltc_parse 的现有能力） ============
def extract_text(path):
    import ltc_parse
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.pdf',):
        r = ltc_parse.parse_pdf(path)
        text = r.get('raw_text') or ''
        if r.get('need_ocr'):
            import fitz, tempfile
            d = fitz.open(path)
            tmpdir = tempfile.gettempdir()
            parts = []
            for i, pg in enumerate(d):
                pix = pg.get_pixmap(dpi=220)
                tmp = os.path.join(tmpdir, '_ctpdf_%d_%d.png' % (os.getpid(), i))
                pix.save(tmp)
                try:
                    parts.append(ltc_parse.ocr_image(tmp))
                finally:
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
            d.close()
            text = '\n'.join(parts)
            ocr = True
        else:
            ocr = False
        return text, ('ocr' if ocr else 'pdf')
    if ext in ('.docx', '.doc'):
        r = ltc_parse.parse_word(path)
        return (r.get('raw_text') or ''), 'word'
    if ext in ('.png', '.jpg', '.jpeg', '.bmp', '.webp', '.tif', '.tiff'):
        return ltc_parse.ocr_image(path), 'image'
    if ext in ('.xlsx', '.xls', '.xlsm'):
        r = ltc_parse.parse_excel(path)
        return (r.get('raw_text') or ''), 'excel'
    if ext in ('.txt', '.csv'):
        txt = open(path, 'r', encoding='utf-8', errors='ignore').read()
        return txt, 'txt'
    raise RuntimeError('不支持的文件类型：' + ext)


# ============ 工具 ============
NUM = r'([0-9][0-9,，\s]*(?:\.[0-9]{1,2})?)'


def _num(s):
    if s is None:
        return None
    t = str(s).replace(',', '').replace('，', '').replace(' ', '')
    # 处理 “123.45万 / 12万”
    m = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*万', str(s))
    if m:
        try:
            return round(float(m.group(1)) * 10000, 2)
        except Exception:
            return None
    m = re.search(r'([0-9]+(?:\.[0-9]+)?)', t)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except Exception:
        return None
    return v if v > 0 else None


def _clean(s):
    s = (s or '').strip()
    s = s.replace('\u3000', ' ').replace('\xa0', ' ')
    s = re.sub(r'^[：:\-—\s、]+', '', s)
    s = re.sub(r'[：:；;，,\s]+$', '', s)
    return s.strip()


def _grab_after(text, labels, maxlen=80):
    """标签后面同一行的值"""
    for lab in labels:
        pat = re.compile(r'(?:^|[\n\r。；;])\s*(?:' + lab + r')\s*[:：]?\s*([^\n\r]{1,' + str(maxlen) + r'})',
                         re.I)
        m = pat.search(text)
        if m:
            v = _clean(m.group(1))
            if v:
                return v
    return ''


def _find_line(text, labels):
    for lab in labels:
        for line in text.split('\n'):
            if re.search(lab, line, re.I):
                return _clean(line)
    return ''


def _date(s):
    if not s:
        return ''
    s = str(s)
    m = re.search(r'(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})', s)
    if m:
        y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return '%s-%02d-%02d' % (y, mo, d)
    m = re.search(r'(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(20\d{2})', s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return '%s-%02d-%02d' % (y, mo, d)
    return ''


def _add_days(dstr, n):
    if not dstr or n is None:
        return ''
    try:
        import datetime
        d = datetime.date(*[int(x) for x in dstr.split('-')])
        return (d + datetime.timedelta(days=int(n))).strftime('%Y-%m-%d')
    except Exception:
        return ''



def _party_clean(s):
    s = (s or '').strip()
    s = re.sub(r'^[（(【\[][^）)】\]]{0,8}[）)】\]]\s*[:：]?\s*', '', s)
    s = re.sub(r'^(?:名称|全称|name)\s*[:：]?\s*', '', s, flags=re.I)
    s = re.sub(r'^[:：\-\s]+', '', s)
    s = re.sub(r'[:：\s]+$', '', s)
    return s.strip()


def parse_contract(path):
    text, src = extract_text(path)
    text = (text or '').replace('\r', '\n')
    # 全角数字/符号规整
    text = text.translate({0xFF10 + i: 0x30 + i for i in range(10)})
    text = text.replace('：', ':')
    flat = re.sub(r'[ \t]+', ' ', text)
    lines = [l.strip() for l in flat.split('\n') if l.strip()]
    low = flat.lower()

    F = {}
    found = {}

    def put(k, v, ev=''):
        if v in (None, ''):
            return
        F[k] = v
        found[k] = (ev or str(v))[:120]

    # ---------- 合同编号 ----------
    v = ''
    for pat in (r'合同编号\s*[:：]?\s*([A-Za-z0-9\-_/#（）()]{2,40})',
                r'合同号\s*[:：]?\s*([A-Za-z0-9\-_/#（）()]{2,40})',
                r'Contract\s*(?:No\.?|Number|#)\s*[:：]?\s*([A-Za-z0-9\-_/#]{2,40})',
                r'(?:^|\n)\s*NO\.?\s*[:：]\s*([A-Za-z0-9\-_/#]{2,40})'):
        m = re.search(pat, flat, re.I)
        if m:
            v = m.group(1).strip()
            break
    put('contract_no', v)

    # ---------- 合同名称 ----------
    v = ''
    m = re.search(r'合同名称\s*:?\s*([^\n]{2,60})', flat)
    if m:
        v = _clean(m.group(1))
    if not v:
        for l in lines[:12]:
            if '合同' in l and len(l) <= 40 and not re.search(r'编号|号\s*:|签署|签订', l):
                v = _clean(l)
                break
    if not v:
        for l in lines[:15]:
            if re.search(r'(销售|采购|出口|进口|技术|工程|设备)\s*合同', l) and len(l) <= 40:
                v = _clean(l)
                break
    put('name', v)

    # ---------- 买卖双方 ----------
    buyer = _grab_after(flat, [r'买方(?:名称)?', r'需方(?:名称)?', r'甲方(?:名称)?',
                               r'Buyer', r'Purchaser', r'Client', r'Customer'], 60)
    seller = _grab_after(flat, [r'卖方(?:名称)?', r'供方(?:名称)?', r'乙方(?:名称)?',
                                r'Seller', r'Supplier', r'Vendor', r'Exporter'], 60)
    if not buyer:
        buyer = _find_line(flat, [r'^\s*(?:买方|需方|甲方)'])
    if not seller:
        seller = _find_line(flat, [r'^\s*(?:卖方|供方|乙方)'])

    buyer = _party_clean(buyer)
    seller = _party_clean(seller)
    def is_ours(s):
        s = (s or '')
        return any(k in s for k in ('休元', '恰云', 'Xiuyuan', 'XIUYUAN', 'QIAYUN', 'Qiayun'))

    cust = ''
    if buyer and not is_ours(buyer):
        cust = buyer
    elif seller and not is_ours(seller):
        cust = seller
    if not cust:
        cust = buyer or seller
    # 去掉 “: XXX公司” 前缀残留
    cust = re.sub(r'^(?:名称|name)\s*:?\s*', '', cust, flags=re.I).strip()
    put('customer_name', cust, cust)

    if buyer:
        put('party_buyer', buyer, buyer)
    if seller:
        put('party_seller', seller, seller)

    # ---------- 币种 ----------
    cur = ''
    if re.search(r'USD|US\$|US\s*DOLLAR|美元', flat, re.I):
        cur = 'USD'
    elif re.search(r'EUR|€|欧元', flat, re.I):
        cur = 'EUR'
    elif re.search(r'RUB|卢布', flat, re.I):
        cur = 'RUB'
    elif re.search(r'RMB|CNY|人民币|￥|¥', flat, re.I):
        cur = 'CNY'
    if not cur:
        cur = 'USD'
    put('currency', cur)

    # ---------- 金额 ----------
    amount = None
    ev = ''
    for lab in (r'合同总价', r'合同总金额', r'合同金额', r'总金额', r'总价', r'价税合计',
                r'含税总价', r'含税总额', r'Contract\s*(?:Price|Amount|Value|Sum)',
                r'Total\s*(?:Amount|Value|Price)', r'Amount'):
        m = re.search(lab + r'[^\n0-9]{0,16}' + NUM, flat, re.I)
        if m:
            amount = _num(m.group(1))
            if amount:
                ev = _clean(m.group(0))[:80]
                break
    if amount is None:
        # 退一步：全文找最大的带两位小数的金额
        cands = [_num(x) for x in re.findall(NUM, flat)]
        cands = [c for c in cands if c and c > 100]
        if cands:
            amount = max(cands)
            ev = '全文最大金额'
    put('amount', amount, ev)

    # 含税总额
    tot = None
    m = re.search(r'(?:价税合计|含税总额|含税总价|Total\s*incl\.?\s*VAT)[^\n0-9]{0,16}' + NUM, flat, re.I)
    if m:
        tot = _num(m.group(1))
    put('total_amt', tot)

    # ---------- 税率 ----------
    rate = None
    m = re.search(r'(?:增值税|税率|VAT|Tax\s*Rate)[^0-9%\n]{0,12}([0-9]{1,2}(?:\.[0-9]{1,2})?)\s*%', flat, re.I)
    if m:
        rate = float(m.group(1))
    if rate is None:
        m = re.search(r'([0-9]{1,2})\s*%\s*(?:增值税|VAT)', flat, re.I)
        if m:
            rate = float(m.group(1))
    put('tax_rate', rate)

    # 税额
    tax = None
    m = re.search(r'(?:税额|增值税额|VAT\s*Amount)[^\n0-9]{0,12}' + NUM, flat, re.I)
    if m:
        tax = _num(m.group(1))
    if tax is None and amount and rate:
        tax = round(amount * rate / 100.0, 2)
    put('tax_amt', tax)

    # ---------- 签订日期 ----------
    sd = ''
    m = re.search(r'(?:签订日期|签署日期|签约日期|合同日期|日期|Date\s*of\s*Sign(?:ing)?|Signing\s*Date|Signed\s*on)'
                  r'[^\n]{0,12}?([0-9]{4}\s*[-/.年]\s*[0-9]{1,2}\s*[-/.月]\s*[0-9]{1,2})', flat, re.I)
    if m:
        sd = _date(m.group(1))
    if not sd:
        m = re.search(r'(?:签订日期|签署日期|签约日期|Date\s*of\s*Sign(?:ing)?)[^\n]{0,20}?'
                      r'([0-9]{1,2}\s*[-/.]\s*[0-9]{1,2}\s*[-/.]\s*[0-9]{4})', flat, re.I)
        if m:
            sd = _date(m.group(1))
    if not sd:
        # 文末签署日期：取全文最后一个合理日期
        alls = re.findall(r'(20\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2})', flat)
        if alls:
            sd = _date(alls[-1])
    put('sign_date', sd)

    # ---------- 贸易条款 ----------
    inc = ''
    m = re.search(r'\b(FOB|CIF|CFR|CPT|CIP|EXW|FCA|DAP|DDP)\b', flat)
    if m:
        inc = m.group(1).upper()
    put('incoterm', inc)

    # ---------- 付款方式 ----------
    pay = _grab_after(flat, [r'付款方式', r'支付方式', r'结算方式', r'Terms?\s*of\s*Payment',
                             r'Payment\s*Terms?', r'Payment'], 60)
    if not pay:
        pay = _find_line(flat, [r'付款方式|支付方式|结算方式|Terms?\s*of\s*Payment'])
    pay = re.sub(r'^.*?(?:付款方式|支付方式|结算方式|Terms?\s*of\s*Payment|Payment\s*Terms?)\s*:?\s*', '', pay, flags=re.I)
    put('pay_term', pay[:60])

    # ---------- 账期 ----------
    cd = None
    for pat in (r'账期[^0-9\n]{0,8}([0-9]{1,3})\s*天',
                r'([0-9]{1,3})\s*天(?:内|之内|以内)?\s*(?:付款|支付|电汇|T/T)',
                r'(?:T/T|TT|电汇)[^0-9\n]{0,12}([0-9]{1,3})\s*(?:days?|天)',
                r'([0-9]{1,3})\s*days?\s*(?:after|from)\s*(?:B/?L|bill|shipment|invoice|date)',
                r'(?:L/C|信用证)[^0-9\n]{0,20}([0-9]{1,3})\s*(?:days?)',
                r'见提单(?:副本)?[^0-9\n]{0,6}([0-9]{1,3})\s*(?:days?|天)'):
        m = re.search(pat, flat, re.I)
        if m:
            try:
                cd = int(m.group(1))
                break
            except Exception:
                pass
    put('credit_days', cd)

    # ---------- 付款到期日 ----------
    due = ''
    m = re.search(r'(?:付款到期日|到期日|最迟付款日|Due\s*Date)[^\n]{0,12}?'
                  r'([0-9]{4}\s*[-/.年]\s*[0-9]{1,2}\s*[-/.月]\s*[0-9]{1,2})', flat, re.I)
    if m:
        due = _date(m.group(1))
    if not due and sd and cd is not None:
        due = _add_days(sd, cd)
    put('pay_due', due)

    # ---------- 兜底金额单位 ----------
    if F.get('amount') and not F.get('total_amt') and F.get('tax_amt'):
        try:
            F['total_amt'] = round(float(F['amount']) + float(F['tax_amt']), 2)
        except Exception:
            pass

    return {
        'kind': 'contract',
        'src': src,
        'text_len': len(text),
        'fields': F,
        'found': found,
        'raw_head': '\n'.join(lines[:60])[:3000],
        'warn': '' if F else '没认出任何字段，可能这份不是合同，或扫描太模糊',
    }
