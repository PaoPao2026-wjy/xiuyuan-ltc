# -*- coding: utf-8 -*-
"""
LTC 线索上传解析器 —— 纯本地，不联网
支持：Excel(.xlsx/.xls) / Word(.docx) / PDF(文字版+扫描版) / 图片(名片)

v2 增强（2026-11-27）：
  1. 名片智能判人/职位/公司（不把职位当人名）
  2. 电话区号反推国家
  3. 产品资料闸门（技术手册不当客户信息抽）
  4. 多候选保留：分不清时全给出来，用户选
"""
import os, re, io, json

# ============ 目标字段（对应 LTC leads） ============
TARGET = ['company','contact','title','phone','email','whatsapp',
          'country','city','address','website','category','demand','note']

# ============ 列名 / 关键词 → 字段 映射表 ============
FIELD_KEYS = [
    ('company', ['客户公司','公司名称','企业名称','公司名','公司','客户名称','客户',
                 'company name','company','customer','organization','corp']),
    ('contact', ['联系人姓名','联系人','姓名','客户姓名','对接人','contact person',
                 'contact','name','full name']),
    ('title', ['职位','职务','岗位','头衔','title','position','job title','designation']),
    ('whatsapp', ['whatsapp','whats app','wa','whatsapp号码']),
    ('phone', ['手机号码','手机号','手机','移动电话','联系电话','联系方式','电话',
               'mobile','phone','tel','telephone','cell','mob']),
    ('email', ['电子邮箱','电子邮件','邮箱','邮件','e-mail','email','mail']),
    ('country', ['国家','国别','country','nation']),
    ('city', ['城市','所在城市','city','town']),
    ('address', ['地址','详细地址','公司地址','address','addr','location']),
    ('website', ['网址','网站','官网','公司网站','website','web','url','site','www']),
    ('demand', ['需求说明','需求','产品需求','采购需求','requirement','demand','need','inquiry']),
    ('note', ['备注','说明','其他说明','remark','note','comment','memo']),
    ('category', ['客户类别','类别','类型','category','type']),
]

# ============ 国家 / 电话区号（前缀越长优先级越高） ============
AREA_CODES = [
    ('+998', '乌兹别克斯坦'), ('+997', '哈萨克斯坦'), ('+996', '吉尔吉斯斯坦'),
    ('+995', '格鲁吉亚'), ('+994', '阿塞拜疆'), ('+993', '土库曼斯坦'),
    ('+992', '塔吉克斯坦'), ('+971', '阿联酋'), ('+966', '沙特阿拉伯'),
    ('+968', '阿曼'), ('+967', '也门'), ('+965', '科威特'), ('+964', '伊拉克'),
    ('+963', '叙利亚'), ('+962', '约旦'), ('+961', '黎巴嫩'), ('+974', '卡塔尔'),
    ('+973', '巴林'), ('+972', '以色列'), ('+977', '尼泊尔'), ('+976', '蒙古'),
    ('+975', '不丹'), ('+992', '塔吉克斯坦'), ('+90', '土耳其'), ('+91', '印度'),
    ('+92', '巴基斯坦'), ('+93', '阿富汗'), ('+94', '斯里兰卡'), ('+95', '缅甸'),
    ('+98', '伊朗'), ('+84', '越南'), ('+82', '韩国'), ('+81', '日本'),
    ('+86', '中国'), ('+66', '泰国'), ('+65', '新加坡'), ('+63', '菲律宾'),
    ('+62', '印度尼西亚'), ('+60', '马来西亚'), ('+55', '巴西'), ('+54', '阿根廷'),
    ('+57', '哥伦比亚'), ('+52', '墨西哥'), ('+49', '德国'), ('+48', '波兰'),
    ('+44', '英国'), ('+43', '奥地利'), ('+41', '瑞士'), ('+39', '意大利'),
    ('+34', '西班牙'), ('+33', '法国'), ('+32', '比利时'), ('+31', '荷兰'),
    ('+27', '南非'), ('+254', '肯尼亚'), ('+255', '坦桑尼亚'), ('+256', '乌干达'),
    ('+234', '尼日利亚'), ('+233', '加纳'), ('+20', '埃及'), ('+212', '摩洛哥'),
    ('+213', '阿尔及利亚'), ('+216', '突尼斯'), ('+1', '美国/加拿大'),
    ('+61', '澳大利亚'), ('+64', '新西兰'),
]
AREA_CODES.sort(key=lambda x: -len(x[0]))

# ============ 职位词（出现即视为职位，不是人名） ============
TITLE_RE = re.compile(
    r'(manager|director|ceo|cto|cfo|coo|cio|president|vice\s*president|\bvp\b|'
    r'engineer|sales|business\s*development|procurement|purchasing|buyer|'
    r'owner|founder|partner|head\s+of|supervisor|coordinator|specialist|'
    r'consultant|representative|executive|officer|assistant|accountant|'
    r'chief|general\s+manager|deputy|technical|commercial|marketing|'
    r'经理|总监|总裁|董事长|总经理|工程师|主管|专员|主任|部长|科长|顾问|助理|'
    r'采购|销售|技术|董事|负责人|主办|会计|文员|副总|厂长)', re.I)

# ============ 公司词（出现即视为公司名） ============
COMPANY_RE = re.compile(
    r'(有限公司|股份有限公司|有限责任|集团|实业|电气|电力|科技|'
    r'\bLLC\b|L\.L\.C|\bLTD\b|L\.T\.D|\bCO\b|\bCOMPANY\b|\bCOMP\b|'
    r'\bCORP\b|\bCORPORATION\b|\bINC\b|\bGMBH\b|\bLIMITED\b|\bLLP\b|'
    r'\bOOO\b|\bMCHJ\b|\bJSC\b|\bPJSC\b|\bFZE\b|\bFZCO\b|\bDMCC\b|\bLLP\b|'
    r'\bGROUP\b|\bHOLDING\b|\bENTERPRISE\b|\bINDUSTRIES\b|\bINDUSTRY\b|'
    r'\bTRADING\b|\bIMPORT\b|\bEXPORT\b|\bENERGY\b|\bPOWER\b|'
    r'\bELECTRIC\b|\bELECTRICAL\b|\bTRANSFORMER\b|\bSWITCHGEAR\b|'
    r'\bSYSTEMS\b|\bSOLUTIONS\b|\bTECHNOLOGIES\b|\bTECHNOLOGY\b|'
    r'\bSERVICES\b|\bMANUFACTURING\b|\bSUPPLY\b|\bEQUIPMENT\b|\bWORKS\b)', re.I)

# ============ 我方名称（绝不当作客户） ============
OUR_NAMES = [
    '上海恰云', '恰云电力', '恰云', 'qiayun', 'qia-yun',
    '上海休元', '休元电力', '休元', 'xiuyuan', 'xiu-yuan',
    '宜兴市休元', '宜兴休元',
]
OUR_LABEL_RE = re.compile(r'^\s*(to|致|收件人|客户方|buyer|client)\s*[:：]', re.I)

# ============ 产品资料特征词（命中 >=4 → 判为非客户资料） ============
DOC_NOISE = [
    'data sheet', 'datasheet', 'technical data', 'specifications',
    'approvals', 'installation', 'dimensions', 'accessories',
    'measuring principle', 'accuracy chart', 'firmware', 'protocol',
    'dlms', 'cosem', 'iec 6', 'en 50', 'en 50160', 'en 50470',
    'kwh', 'kvar', 'power quality', 'type approved', 'three-phase',
    '产品说明书', '技术参数', '安装说明', '使用手册', '操作手册',
    '规格书', '技术规格', '产品样本', '产品目录',
]

def _norm(s):
    if s is None: return ''
    s = str(s)
    s = s.replace('\u3000',' ').replace('\xa0',' ')
    s = re.sub(r'[\s_\-·・:：()（）\[\]【】]+', '', s)
    return s.strip().lower()

def map_column(name):
    n = _norm(name)
    if not n: return None
    for field, keys in FIELD_KEYS:
        for k in keys:
            kn = _norm(k)
            if n == kn or n.startswith(kn) or kn in n:
                return field
    return None

def clean_val(v):
    if v is None: return ''
    s = str(v).strip()
    s = s.replace('\u3000', ' ').replace('\xa0', ' ')
    if s.lower() in ('none','null','nan','n/a','-','—','无'): return ''
    return s

def looks_like_product_doc(text):
    """判：这份东西是不是产品资料（而不是客户信息）"""
    if not text: return False
    low = text.lower()
    hits = sum(1 for w in DOC_NOISE if w in low)
    return hits >= 4

def is_our_company(name):
    if not name: return False
    low = name.lower()
    return any(o.lower() in low for o in OUR_NAMES)

def country_from_phone(phone):
    if not phone: return ''
    m = re.search(r'\+\d{1,4}', phone)
    if not m: return ''
    code = m.group(0)
    for c, cn in AREA_CODES:
        if code.startswith(c):
            return cn
    return ''

def company_from_domain(web):
    """从网址反推公司名：emiratestransformer.com -> Emirates Transformer"""
    if not web: return ''
    m = re.search(r'(?:https?://)?(?:www\.)?([a-z0-9\-]+)\.', web.lower())
    if not m: return ''
    d = m.group(1)
    if len(d) < 4 or d in ('mail','info','smtp','web','site'): return ''
    # 按常见词拆：emiratestransformer -> Emirates + Transformer
    words = ['transformer','switchgear','electric','electrical','power','energy',
             'group','trading','import','export','industry','industries','systems',
             'solutions','technology','technologies','services','equipment','supply']
    for w in words:
        if d.endswith(w) and len(d) > len(w) + 3:
            pre = d[:-len(w)]
            return (pre.capitalize() + ' ' + w.capitalize()).strip()
    return d.capitalize()

# ============ 1. Excel ============
def parse_excel(path):
    from openpyxl import load_workbook
    out = {'kind':'excel', 'sheets':[], 'raw_text':''}
    ext = os.path.splitext(path)[1].lower()
    if ext == '.xls':
        raise RuntimeError('老版 .xls 需要另存为 .xlsx（系统未装 xlrd）')
    wb = load_workbook(path, data_only=True, read_only=True)
    for ws in wb.worksheets:
        rows_raw = list(ws.iter_rows(values_only=True))
        if not rows_raw: continue
        best_i, best_cnt = 0, -1
        for i, r in enumerate(rows_raw[:10]):
            cells = [c for c in r if clean_val(c)]
            if len(cells) < 2: continue
            mapped = sum(1 for c in cells if map_column(c))
            score = mapped * 100 + len(cells)
            if score > best_cnt:
                best_cnt, best_i = score, i
        header = [clean_val(c) for c in rows_raw[best_i]]
        colmap = {}
        for idx, h in enumerate(header):
            f = map_column(h)
            if f and f not in colmap.values():
                colmap[idx] = f
        data = []
        for r in rows_raw[best_i+1:]:
            item = {}
            for idx, f in colmap.items():
                if idx < len(r):
                    v = clean_val(r[idx])
                    if v: item[f] = v
            if len(item) >= 1 and any(v for v in item.values()):
                # 补：国家从电话区号
                if not item.get('country') and item.get('phone'):
                    cc = country_from_phone(item['phone'])
                    if cc: item['country'] = cc
                data.append(item)
        out['sheets'].append({
            'name': ws.title,
            'header': header,
            'mapped': {header[i]: f for i, f in colmap.items()},
            'rows': data,
        })
    wb.close()
    out['raw_text'] = '\n'.join(
        ' | '.join(clean_val(c) for c in r if clean_val(c))
        for sh in out['sheets'] for r in [sh['header']])
    return out

# ============ 2. Word ============
def parse_word(path):
    from docx import Document
    doc = Document(path)
    lines = []
    for p in doc.paragraphs:
        t = p.text.strip()
        if t: lines.append(t)
    tbl_text = []
    for tb in doc.tables:
        for row in tb.rows:
            cells = [clean_val(c.text) for c in row.cells]
            cells = [c for c in cells if c]
            if cells: tbl_text.append(' | '.join(cells))
    text = '\n'.join(lines + tbl_text)
    return {'kind':'word', 'raw_text': text, 'lines': lines}

# ============ 3. PDF ============
def parse_pdf(path):
    import fitz
    doc = fitz.open(path)
    pages_text = []
    for pg in doc:
        pages_text.append(pg.get_text('text'))
    n_pages = len(doc)
    doc.close()
    text = '\n'.join(pages_text)
    need_ocr = len(text.strip()) < 20 and n_pages > 0
    return {'kind':'pdf', 'raw_text': text, 'pages': n_pages, 'need_ocr': need_ocr}

# ============ 4. 图片 OCR ============
_rapid = None
def _get_rapid():
    global _rapid
    if _rapid is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _rapid = ('rapid', RapidOCR())
        except Exception as e1:
            _rapid = ('win', str(e1))
    return _rapid

def ocr_image(path):
    eng = _get_rapid()
    if eng[0] == 'rapid':
        try:
            res, _ = eng[1](path)
            if res:
                return '\n'.join(r[1] for r in res)
            return ''
        except Exception:
            pass
    try:
        import asyncio
        from winsdk.windows.media.ocr import OcrEngine
        from winsdk.windows.globalization import Language
        from winsdk.windows.graphics.imaging import BitmapDecoder
        from winsdk.windows.storage import StorageFile, FileAccessMode
    except Exception:
        return ''       # 非 Windows 或没装 winsdk：OCR 跳过，不抛异常
    async def _do():
        f = await StorageFile.get_file_from_path_async(path)
        st = await f.open_async(FileAccessMode.READ)
        dec = await BitmapDecoder.create_async(st)
        bmp = await dec.get_software_bitmap_async()
        e = OcrEngine.try_create_from_language(Language('zh-Hans-CN'))
        return await e.recognize_async(bmp)
    r = asyncio.run(_do())
    return '\n'.join(' '.join(w.text for w in ln.words) for ln in r.lines)

# ============ 5. 从纯文本抽字段 ============
PHONE_RE = re.compile(r'(?:(?:\+|00)\d{1,3}[\s\-]?)?(?:\(?\d{2,4}\)?[\s\-]?)?\d{3,4}[\s\-]?\d{3,4}[\s\-]?\d{0,4}')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
WEB_RE   = re.compile(r'(?:https?://)?(?:www\.)?[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.(?:com|cn|uz|kz|tm|kg|tj|az|ru|tr|net|org|io|co|ae|sa|qa|kw|om|bh|de|uk|fr|it|es|nl|pl|jp|kr|in|pk|vn|id|my|th|ph|eg|za|ke|ng|br|mx|au|nz)\b(?:/[^\s]*)?', re.I)

LABELS = {
    'company': ['公司名称','公司名','客户公司','企业名称','单位名称','公司','企业','company','company name'],
    'contact': ['联系人','姓名','对接人','contact','name'],
    'title':   ['职位','职务','岗位','title','position'],
    'phone':   ['手机','电话','联系电话','联系方式','tel','phone','mobile','mob','cell'],
    'email':   ['邮箱','邮件','电子邮箱','email','e-mail','mail'],
    'whatsapp':['whatsapp','wa'],
    'country': ['国家','国别','country'],
    'city':    ['城市','city'],
    'address': ['地址','address'],
    'website': ['网址','网站','官网','website','web','url'],
    'demand':  ['需求说明','产品需求','采购需求','需求','requirement','demand'],
    'note':    ['备注','说明','remark','note'],
}
ALL_LABEL_NORMS = [ _norm(k) for ks in LABELS.values() for k in ks ]

def _tidy(field, v):
    """字段值统一清洗：电话类去掉 Fax/传真 尾巴"""
    if not v: return v
    if field in ('phone', 'whatsapp'):
        mf = re.search(r'\bfax\b|传真', v, re.I)
        if mf and mf.start() > 0:
            v = v[:mf.start()].strip()
        v = re.sub(r'\s{2,}', ' ', v).strip(' /-—')
    return v

def _strip_label_prefix(s):
    """去掉 'Contact person:' / 'person:' 这类残留前缀"""
    s = re.sub(r'^\s*(contact\s*person|contact|name|person|tel|phone|mobile|'
               r'mob|cell|email|e-mail|mail|web|website|url|position|title|'
               r'company|address|addr)\s*[:：]\s*', '', s, flags=re.I)
    return s.strip()

_CUT_RX = None
def _cut_at_next_label(v):
    """一行里挤了两项时（如「乌兹别克斯坦 城市：塔什干」），在下一个标签前截断"""
    global _CUT_RX
    if not v:
        return v
    if _CUT_RX is None:
        keys = sorted({k for ks in LABELS.values() for k in ks if len(k) >= 2}, key=len, reverse=True)
        _CUT_RX = [(k, re.compile(r'\s{0,3}' + r'\s*'.join(re.escape(c) for c in k) + r'\s*[:：]', re.I))
                   for k in keys]
    cut = None
    for _k, rx in _CUT_RX:
        m = rx.search(v)
        if m and m.start() > 0 and (cut is None or m.start() < cut):
            cut = m.start()
    if cut:
        v = v[:cut]
    return v.strip(' -—/|、,;，；')

def _pairs_in_line(ln):
    """把「国家：乌兹别克斯坦  城市：塔什干」拆成 [('country',...),('city',...)]；不是多标签行就返回 None"""
    if not ln:
        return None
    pos = []
    for field, keys in LABELS.items():
        for k in keys:
            if len(_norm(k)) < 2:
                continue
            rx = re.compile(r'(?:^|\s{0,4})' + r'\s*'.join(re.escape(c) for c in k) + r'\s*[:：]', re.I)
            for m in rx.finditer(ln):
                pos.append((m.start(), m.end(), field, len(_norm(k))))
    if len(pos) < 2:
        return None
    pos.sort()
    # 去掉同一位置重复命中，保留最长标签
    keep = []
    for p in pos:
        if keep and p[0] == keep[-1][0]:
            if p[3] > keep[-1][3]:
                keep[-1] = p
            continue
        keep.append(p)
    if len(keep) < 2:
        return None
    out = []
    for i, (st, en, field, _kl) in enumerate(keep):
        end = keep[i + 1][0] if i + 1 < len(keep) else len(ln)
        out.append((field, ln[en:end].strip(' ,;，；|/-')))
    return out

def extract_from_text(text, is_image=False):
    """从任意文本里抠字段。返回 (dict, rest)"""
    if not text: return {}, []
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    got = {}
    used = set()
    candidates = {}   # 多候选：{'company': [...], 'contact': [...], 'title': [...]}

    # ---- A. 标签行 ----
    for i, ln in enumerate(lines):
        low = _norm(ln)
        # A0. 一行里有多组「标签：值」→ 一次全拆开（「国家：XX  城市：YY」这种）
        _pairs = _pairs_in_line(ln)
        if _pairs:
            _filled = False
            for _f, _raw in _pairs:
                if _f in got:
                    continue
                _v = clean_val(_strip_label_prefix(_raw))
                if _v and len(_v) <= 120:
                    _v = _tidy(_f, _v)
                    if _v:
                        got[_f] = _v
                        _filled = True
            if _filled:
                used.add(i)
                continue
        for field, keys in LABELS.items():
            if field in got: continue
            for k in keys:
                kn = _norm(k)
                if not kn: continue
                pat = r'\s*'.join(re.escape(ch) for ch in k)
                m = re.match(r'^\s*' + pat + r'\s*[:：.。\-—]?\s*(.*)$', ln, re.I)
                if m and _norm(ln).startswith(kn):
                    val = clean_val(_cut_at_next_label(_strip_label_prefix(m.group(1))))
                    if field == 'company' and re.match(r'^(地址|城市|国家|电话|手机|邮箱|网址|联系人)', val or ''):
                        val = ''
                    if not val and i+1 < len(lines):
                        nxt = lines[i+1]
                        if not any(_norm(nxt).startswith(kk) for kk in ALL_LABEL_NORMS):
                            val = clean_val(nxt)
                    if val and len(val) <= 120:
                        val = _tidy(field, val)
                        if val:
                            got[field] = val
                            used.add(i)
                    break

    # ---- B. 邮箱 / 网址 / 电话 ----
    body = '\n'.join(lines)
    # 邮箱：优先"有人名的"（不是 info@/contact@/sales@ 这类通用）
    if 'email' not in got:
        mails = []
        for m in EMAIL_RE.finditer(body):
            e = m.group(0)
            if e not in mails: mails.append(e)
        if mails:
            personal = [e for e in mails if not re.match(r'^(info|contact|sales|admin|office|support|service|enquiry|inquiry|mail)@', e, re.I)]
            got['email'] = (personal[0] if personal else mails[0])
    # 网址
    if 'website' not in got:
        cands = [m.group(0) for m in WEB_RE.finditer(body) if '@' not in m.group(0)]
        picked = ''
        for c in cands:
            if 'www.' in c.lower(): picked = c; break
        if not picked and cands: picked = cands[0]
        if picked: got['website'] = picked
    # 电话：优先手机（区号 + 9~12 位），其次固话；去掉传真
    if 'phone' not in got:
        mobiles, fixed = [], []
        for m in PHONE_RE.finditer(body):
            p = m.group(0).strip()
            # 串里带 Fax/传真 → 截断到前面
            mf = re.search(r'\bfax\b|传真', p, re.I)
            if mf:
                p = p[:mf.start()].strip()
            if not p: continue
            digits = re.sub(r'\D', '', p)
            if not (7 <= len(digits) <= 15): continue
            # 排掉传真上下文
            ctx_start = max(0, m.start() - 12)
            ctx = body[ctx_start:m.start()].lower()
            if 'fax' in ctx or '传真' in ctx: continue
            if p.startswith('+') and not p.replace('+','').startswith('0'):
                mobiles.append(p)
            else:
                fixed.append(p)
        uniq = []
        for p in (mobiles + fixed):
            norm = re.sub(r'\D', '', p)
            if not any(re.sub(r'\D','',q) == norm for q in uniq):
                uniq.append(p)
        if uniq:
            got['phone'] = uniq[0]
            if len(uniq) > 1:
                got['phone_alt'] = uniq[1]

    # ---- C. 公司名（排除我方）----
    comp_cands = []
    for i, ln in enumerate(lines):
        if i in used: continue
        s = clean_val(ln)
        if not s or len(s) > 90: continue
        # 跳过 "To: xxx" 这种收件人标签（那是买方）
        is_to = bool(OUR_LABEL_RE.match(s))
        if is_to:
            # To: 后面如果是我方 → 直接排除；如果是别人 → 那是客户
            target = OUR_LABEL_RE.sub('', s).strip()
            if is_our_company(target):
                used.add(i); continue
            if target and len(target) >= 3:
                comp_cands.insert(0, (i, target))
            continue
        if is_our_company(s):
            used.add(i); continue
        if COMPANY_RE.search(s):
            comp_cands.append((i, s))
    if comp_cands:
        # 优先含"有限公司/LLC/JSC"且长度合理的；再挑最长的
        def score_comp(t):
            s = t[1]
            sc = 0
            if re.search(r'(有限公司|LTD|LLC|JSC|PJSC|CORP|GMBH|FZE|FZCO|MCHJ|OOO)', s, re.I): sc += 50
            sc += min(len(s), 60)
            return -sc
        comp_cands.sort(key=score_comp)
        got['company'] = comp_cands[0][1]
        used.add(comp_cands[0][0])
        candidates['company'] = [c[1] for c in comp_cands[:5]]

    # ---- D. 名片/短文本：人名 vs 职位（关键：先认职位，再认人名）----
    title_cands = []
    name_cands = []
    for i, ln in enumerate(lines):
        if i in used: continue
        s = clean_val(ln)
        if not s or len(s) > 80: continue
        if s in (got.get('company'), got.get('email'), got.get('website'), got.get('phone')):
            continue
        if '@' in s or re.match(r'^[\d\s\+\-\(\)]+$', s): continue
        # 职位
        if TITLE_RE.search(s) and len(s) <= 70:
            title_cands.append((i, _strip_label_prefix(s)))
            continue
        # 中文人名 2-4 字
        if re.fullmatch(r'[\u4e00-\u9fa5]{2,4}', s.replace(' ', '')):
            name_cands.append((i, s.replace(' ', '')))
            continue
        # 英文人名：首字母大写 2-4 个单词，且不含职位词/公司词
        words = s.split()
        if 2 <= len(words) <= 4 and all(re.fullmatch(r"[A-Z][a-zA-Z'\-\.]*", w) for w in words):
            if not TITLE_RE.search(s) and not COMPANY_RE.search(s):
                name_cands.append((i, s))
                continue

    if 'title' not in got and title_cands:
        got['title'] = title_cands[0][1]
        used.add(title_cands[0][0])
        if len(title_cands) > 1:
            candidates['title'] = [t[1] for t in title_cands[:5]]
    if 'contact' not in got and name_cands:
        got['contact'] = name_cands[0][1]
        used.add(name_cands[0][0])
        if len(name_cands) > 1:
            candidates['contact'] = [n[1] for n in name_cands[:5]]

    # ---- E. 公司还空 → 用域名反推（但自家域名不推，避免把"qiayun-power"当客户）----
    if 'company' not in got and got.get('website'):
        d = company_from_domain(got['website'])
        if d and not is_our_company(d) and not is_our_company(got['website']):
            got['company'] = d
            got.setdefault('_company_from_domain', True)

    # ---- F. 国家：用户没填 → 电话区号反推 ----
    if not got.get('country') and got.get('phone'):
        cc = country_from_phone(got['phone'])
        if cc: got['country'] = cc
    if not got.get('country') and got.get('phone_alt'):
        cc = country_from_phone(got['phone_alt'])
        if cc: got['country'] = cc

    # 清理辅助键
    got.pop('_company_from_domain', None)

    rest = [l for i, l in enumerate(lines) if i not in used]
    if candidates:
        got['_candidates'] = candidates
    return got, rest

# ============ 统一入口 ============
OCR_INSTALL_HINT = ('服务器未启用 OCR 引擎，图片/扫描件无法识别。'
                    '管理员请在服务器执行：cd /opt/xiuyuan-ltc && '
                    '.venv/bin/pip install -r requirements.txt && systemctl restart ltc')

def ocr_engine_ok():
    """当前进程是否具备图片 OCR 能力（Linux 用 rapidocr，Windows 另有 winsdk 兜底）"""
    eng = _get_rapid()
    if eng[0] == 'rapid':
        return True
    try:
        from winsdk.windows.media.ocr import OcrEngine  # noqa: F401
        return True
    except Exception:
        return False

def parse_any(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in ('.xlsx', '.xls', '.xlsm'):
            return parse_excel(path)
        if ext in ('.docx', '.doc'):
            r = parse_word(path)
        elif ext == '.pdf':
            r = parse_pdf(path)
            if r.get('need_ocr'):
                import fitz, tempfile
                d = fitz.open(path)
                txts = []
                tmpdir = tempfile.gettempdir()
                for i, pg in enumerate(d):
                    pix = pg.get_pixmap(dpi=200)
                    tmp = os.path.join(tmpdir, '_ltcpdf_%d_%d.png' % (os.getpid(), i))
                    pix.save(tmp)
                    txts.append(ocr_image(tmp))
                    try: os.remove(tmp)
                    except Exception: pass
                d.close()
                r['raw_text'] = '\n'.join(txts)
                r['ocr'] = True
        elif ext in ('.png','.jpg','.jpeg','.bmp','.webp','.tif','.tiff'):
            r = {'kind':'image', 'raw_text': ocr_image(path)}
        else:
            raise RuntimeError('不支持的文件类型：' + ext)

        text = r.get('raw_text', '') or ''

        # 图片 / 扫描件识别为空：区分「服务器没装引擎」和「图里确实没字」，不静默失败
        if not text.strip() and r.get('kind') in ('image', 'pdf'):
            if not ocr_engine_ok():
                return {'kind': 'error', 'error': OCR_INSTALL_HINT, 'ocr_missing': True}
            if r.get('kind') == 'image':
                return {'kind': 'error',
                        'error': '图片里没识别到文字，换一张更清晰、正面正着拍的照片再试'}
            return {'kind': 'error',
                    'error': '这份 PDF 里没有可提取的文字（扫描件），也没识别到内容，换清晰些的文件再试'}
        # 产品资料闸门
        if looks_like_product_doc(text):
            r['is_product_doc'] = True
            r['fields'] = {}
            r['rest'] = [l for l in text.split('\n') if l.strip()][:40]
            r['warn'] = '这份看起来是产品资料/说明书，不像是客户信息。如果是客户资料，请手动填写。'
            return r

        got, rest = extract_from_text(text, is_image=(r.get('kind') == 'image'))
        r['fields'] = got
        r['rest'] = rest
        return r
    except Exception as e:
        return {'kind':'error', 'error': str(e)}

if __name__ == '__main__':
    import sys
    for p in sys.argv[1:]:
        print('='*70)
        print('文件:', p)
        r = parse_any(p)
        print('类型:', r.get('kind'), '| 错误:', r.get('error',''))
        if r.get('is_product_doc'): print('!! 判定为产品资料')
        if r.get('kind') == 'excel':
            for sh in r['sheets']:
                print('  sheet:', sh['name'], '| 映射:', json.dumps(sh['mapped'], ensure_ascii=False))
                for row in sh['rows']:
                    print('   ', json.dumps(row, ensure_ascii=False))
        else:
            print('  字段:', json.dumps(r.get('fields',{}), ensure_ascii=False, indent=1))
