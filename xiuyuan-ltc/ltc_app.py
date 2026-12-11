# -*- coding: utf-8 -*-
"""
休元外贸 LTC 系统 · 后端
零依赖：http.server + sqlite3，双击即跑，数据全存本机 ltc.db
"""
import json, os, re, socket, sqlite3, sys, threading, time, webbrowser, csv, io, queue
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, 'ltc.db')
UI = os.path.join(BASE, 'ltc_ui.html')
PORT0 = int(os.environ.get('LTC_PORT') or 8911)

# ============ 数据版本号（实时同步）============
REV = {'n': 0}
REV_LOCK = threading.Lock()
REV_WAITERS = []

BK_DIR = os.path.join(BASE, 'backups')

def backup_db(tag='auto', keep=48):
    """整库热备一份（sqlite backup API，WAL 安全），只留最近 keep 份"""
    try:
        if not os.path.isdir(BK_DIR):
            os.makedirs(BK_DIR)
        fn = os.path.join(BK_DIR, 'ltc_%s_%s.db' % (time.strftime('%Y%m%d_%H%M%S'), tag))
        src = sqlite3.connect(DB)
        dst = sqlite3.connect(fn)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        fs = sorted([x for x in os.listdir(BK_DIR) if x.startswith('ltc_') and x.endswith('.db')])
        for x in fs[:-keep]:
            try:
                os.remove(os.path.join(BK_DIR, x))
            except Exception:
                pass
        return fn
    except Exception:
        return ''

def _bk_loop():
    while True:
        try:
            backup_db('hourly')
        except Exception:
            pass
        time.sleep(3600)
    return

try:
    if not getattr(sys, '_ltc_bk_started', False):
        sys._ltc_bk_started = True
        t = threading.Thread(target=_bk_loop)
        t.daemon = True
        t.start()
except Exception:
    pass

def bump():
    """任何写操作提交后调用：版本号 +1，并把新版本推给所有在线浏览器"""
    with REV_LOCK:
        REV['n'] += 1
        n = REV['n']
        ws = list(REV_WAITERS)
    for q in ws:
        try:
            q.put_nowait(n)
        except Exception:
            pass
    return n

# ============ 字典（全系统唯一来源） ============
COUNTRIES = ['乌兹别克斯坦','哈萨克斯坦','吉尔吉斯斯坦','塔吉克斯坦','土库曼斯坦',
             '阿塞拜疆','俄罗斯','土耳其','阿联酋','沙特','肯尼亚','越南','印尼']
SOURCES = ['中国制造网','阿里国际站','独立站','新媒体推广',
           'LinkedIn','Facebook','Instagram','Telegram','YouTube','TikTok','WhatsApp',
           '展会','老客户转介绍','市场开发','邮件开发','客户主动询盘']
GRADES = ['A 高意向','B 一般意向','C 弱意向']
LEAD_ST = ['初次联系','持续跟进','转机会点','暂时搁置','无效关闭']
CLOSE_REASONS = ['价格过高','无采购计划','联系不上','找到替代供应商','项目取消','资质不符']
STAGES = ['立项','报价','合同','生产','采购','仓储','发货','回款','完成']
PTYPES = ['成套项目','元器件供货','技术服务','设备改造','备件供应']
CURRS = ['USD','CNY','EUR','UZS','KZT']
FX = {'USD': 1.0, 'CNY': 0.14, 'EUR': 1.08, 'UZS': 0.000080, 'KZT': 0.0021}
INCOTERMS = ['FOB','CIF','CFR']
PAY_TERMS = ['100% 前 T/T（预付全款）',
             '30% 定金 + 70% 尾款（提单副本/出货前付清）',
             '50% 定金 + 50% 尾款（提单副本/出货前付清）']
QUOTE_ST = ['待发出','已发出','客户接受','客户拒绝','已过期']
CONTRACT_ST = ['待签','执行中','已完成','已终止']
IB_ST = ['待入库','已入库']

# 需要审核的单据 + 有审核权的人
AUDIT_TBLS = ['purchases', 'inbounds', 'outbounds', 'shipments', 'payments', 'payments_out']
AUDIT_ALLOW = ['张伟', '熊丽君', '夏丽珍']

PROD_ST = ['待排产','生产中','已完工','已入库']
PO_ST = ['待下单','已下单','在途','已入库']
OUT_ST = ['待出库','已装箱','已出库']
SHIP_ST = ['待发运','已报关','在途','已到港','已签收']
PAY_ST = ['待确认','部分回款','已结清']
PAY_METHODS = ['T/T 电汇','L/C 信用证','D/P 托收','现金','其他']
PAYOUT_ST = ['待确认', '已确认']       # 付款单：财务核实后置「已确认」才计入已付

# 10 个角色（权限矩阵）
ROLES = [
    {'uname':'张伟',   'en':'',       'dept':'总经理室',          'role':'总经理 / 市场负责人', 'perms':['*']},
    {'uname':'熊丽君', 'en':'June',   'dept':'国贸部',            'role':'国贸部负责人',        'perms':['dash','customers','leads','opps','reviews','projects','flow','quotes','contracts','payments','production','db-trade','rates']},
    {'uname':'高振永', 'en':'',       'dept':'国贸部',            'role':'外贸技术支持',        'perms':['dash','customers','projects','production','purchases','quotes','db-prod','db-mat','rates','opps','reviews']},
    {'uname':'王嘉译', 'en':'',       'dept':'新媒体运营·AI中心', 'role':'负责人',              'perms':['dash','customers','leads','db-media']},
    {'uname':'陈可雨', 'en':'Coey',   'dept':'国贸部',            'role':'外贸助理',            'perms':['dash','customers','leads','opps','quotes','contracts']},
    {'uname':'陈雨诗', 'en':'Cici',   'dept':'国贸部',            'role':'外贸行政人事',        'perms':['dash','logs']},
    {'uname':'张茹滟', 'en':'Candy',  'dept':'国贸部',            'role':'中国制造网平台运营',  'perms':['dash','customers','leads','db-made','db-media']},
    {'uname':'李艳英', 'en':'',       'dept':'采购部',            'role':'采购',                'perms':['dash','purchases','production','db-prod','db-mat','rates','opps','reviews']},
    {'uname':'夏丽珍', 'en':'',       'dept':'财务部',            'role':'财务',                'perms':['dash','payments','payments_out','contracts','quotes','production','purchases','db-fin','rates']},
]
REVIEW_STEPS = ['业务初评','技术评审','商务评审','采购评审','负责人复核','总经理终审']

# 生产订单 · 合同条款默认值（新建时自动带出，可改）
PROD_TERMS = {
    'qc_req':      '按生产厂家规定执行。技术标准按国家/行业现行标准及生产厂家企业标准执行；供方对质量负责的条件和期限按生产厂家质保条款执行。',
    'deliv_mode':  '供方送货至需方指定地点',
    'ship_mode':   '汽运',
    'freight_by':  '供方承担',
    'pack_std':    '按供货工厂标准；包装物的供应由供方负责，包装物不回收。',
    'accept_std':  '按生产厂家要求执行。需方收货后应在 7 日内提出书面异议，逾期视为验收合格。',
    'spare_parts': '按生产厂家要求随机配备，与主机一同供货。',
}

# 对内报价（成本/税费）：谁能看 / 谁只读
FEE_TPL = [
    # (分组, 科目, 取数口径, 必填性)
    ('货品与制造', '采购-外购设备',   '按供应商含税报价（成套柜/变压器/箱变/充电桩）', '必填'),
    ('货品与制造', '采购-料件元器件', '按 BOM 采购价（铜排/断路器/综保/电缆）',        '必填'),
    ('货品与制造', '生产-人工',       '按工时 / 台套折算',                            '必填'),
    ('货品与制造', '生产-制造费用',   '水电、折旧、工装分摊',                          '必填'),
    ('货品与制造', '技术-设计与调试', '按项目（继保整定、现场调试指导）',             '视情况'),
    ('货品与制造', '包装-出口木箱',   '按柜型 / 体积（免熏蒸或胶合板箱）',            '必填'),
    ('货品与制造', '标识-铭牌唛头',   '按件（英文/俄文铭牌、运输唛头）',              '视情况'),
    ('货品与制造', '随机文件',        '按套（说明书、合格证、出厂试验报告）',         '视情况'),
    ('国内段与出口手续', '国内运输',        '工厂 → 港口（按柜型/公里）',        '必填'),
    ('国内段与出口手续', '装柜加固',        '掏箱、绑扎、加固、装柜拍照',        '视情况'),
    ('国内段与出口手续', '报关费',          '按票',                              '必填'),
    ('国内段与出口手续', '商检/IPPC 熏蒸',  '木质包装熏蒸、植检',                '视情况'),
    ('国内段与出口手续', '产地证 CO',       '客户清关需要时出具',                '视情况'),
    ('国内段与出口手续', '出口认证/测试',   'CE / IEC / 型式试验分摊',           '视情况'),
    ('国内段与出口手续', '港口杂费 THC',    '订舱、文件费、码头操作费',          '必填'),
    ('国内段与出口手续', '海关查验/安保',   '查验、安保、堆存',                  '视情况'),
    ('国际运输与保险', '国际运费',        '海运/铁路/空运（按柜型+目的港）',     '必填'),
    ('国际运输与保险', '运输保险',        '按货值 × 0.3% 左右（CIF 必买）',      '必填'),
    ('国际运输与保险', '目的港费用 DTH',  '客户指定货代时先问清',               '视情况'),
    ('国际运输与保险', '目的地内陆运输',  'DDP / 门到门条款才有',               '视情况'),
    ('税费', '出口关税',        '按 HS 编码（多数电力设备免征）',   '视情况'),
    ('税费', '增值税/退税冲减', '按退税率，可填负数冲减成本',       '视情况'),
    ('税费', '目的国进口关税',  '按 HS 编码 + DDP 条款计',         '视情况'),
    ('税费', '目的国 VAT',      '按目的国税率 + DDP 条款计',       '视情况'),
    ('商务与资金', '佣金/中间人',   '按合同比例',                     '视情况'),
    ('商务与资金', '银行费用',      '信用证、电汇手续费',             '视情况'),
    ('商务与资金', '汇率损失/锁汇', '按合同金额 × 点数',              '视情况'),
    ('商务与资金', '质保金/售后备件', '按合同额 1–3% 计提',           '视情况'),
    ('商务与资金', '差旅/验厂接待', '按人次',                        '视情况'),
    ('商务与资金', '样品/展品',     '按件（展会样机、打样）',         '视情况'),
    ('商务与资金', '认证分摊/年费', '按项目年摊',                    '视情况'),
    ('兜底', '其他费用', '兜底项，上面没覆盖的写这里', '视情况'),
]


def fee_tpl_rows(quote_id, exists):
    out = []
    for dept, name, spec, need in FEE_TPL:
        if (dept, name) in exists:
            continue
        out.append({'quote_id': quote_id, 'dept': dept, 'name': name, 'spec': spec,
                    'qty': '', 'unit': '', 'amount': '', 'note': need})
    return out


QUOTE_IN_ALLOW = ['张伟', '高振永', '熊丽君', '夏丽珍', '陈可雨']
QUOTE_RO = ['高振永']
# 财务（夏丽珍）在「报价阶段」才参与：能看全部报价、能给标记，不能改金额/毛利率
PUR_SEE = ('李艳英', '张伟', '高振永', '夏丽珍')   # 采购单可见：采购 / 总经理 / 技术 / 财务

# ===== 线索池 B/C 线索「超 3 天没看 / 没处理」提醒 =====
LEAD_REMIND_DAYS = 3        # 入池满 3 天还没动静
LEAD_REMIND_HOURS = 24      # 提醒间隔（每个线索每天最多提一条）
LEAD_REMIND_WHO = ('熊丽君',)   # 超期提醒只发这几位（泡姐 12-08 10:51：要提醒熊丽君）
LEAD_DEAD_ST = ('', '新线索', '初次联系')   # 这几个状态算「没处理」
LEAD_SKIP_ST = ('转机会点', '已成交', '已放弃', '已关闭', '无效', '暂时搁置')


def lead_is_bc(grade):
    g = (grade or '').strip().upper()
    return g[:1] in ('B', 'C')


def lead_remind_due(c):
    """返回需要提醒的 B/C 线索：没看过 或 没处理，且入池 >= 3 天"""
    now = datetime.now()
    out = []
    for r in c.execute('SELECT * FROM leads ORDER BY id').fetchall():
        d = row2dict(r)
        if not lead_is_bc(d.get('grade')):
            continue
        st = (d.get('status') or '').strip()
        if st in LEAD_SKIP_ST:
            continue
        try:
            cd = datetime.strptime((d.get('created') or '')[:16], '%Y-%m-%d %H:%M')
        except Exception:
            try:
                cd = datetime.strptime((d.get('created') or '')[:10], '%Y-%m-%d')
            except Exception:
                continue
        days = (now - cd).days
        if days < LEAD_REMIND_DAYS:
            continue
        ff = (d.get('first_follow') or '').strip()
        viewed = (d.get('viewed_at') or '').strip()
        unviewed = (viewed == '')
        unhandled = (ff == '') and (st in LEAD_DEAD_ST)
        lf = (d.get('last_follow') or '').strip()
        stale = False
        if lf:
            try:
                try:
                    lfd = datetime.strptime(lf[:16], '%Y-%m-%d %H:%M')
                except Exception:
                    lfd = datetime.strptime(lf[:10], '%Y-%m-%d')
                stale = (now - lfd).days >= LEAD_REMIND_DAYS
            except Exception:
                stale = False
        else:
            stale = True
        if not (unviewed or unhandled or stale):
            continue
        out.append({'id': d.get('id'), 'lead_no': d.get('lead_no'), 'company': d.get('company'),
                    'country': d.get('country'), 'contact': d.get('contact'), 'phone': d.get('phone'),
                    'grade': d.get('grade'), 'status': st, 'owner': d.get('owner'),
                    'days': days, 'unviewed': unviewed, 'unhandled': unhandled, 'stale': stale,
                    'viewed_by': d.get('viewed_by') or '', 'viewed_at': viewed,
                    'created': d.get('created')})
    out.sort(key=lambda x: -x['days'])
    return out


def _rk(box, user):
    return '%s::%s' % (box, user or '')


def _remind_last(c, key):
    try:
        r = c.execute('SELECT v FROM settings WHERE k=?', (key,)).fetchone()
        return (r[0] if r else '') or ''
    except Exception:
        return ''


def _remind_ack(c, key, when=None):
    val = when or nowstr()
    r = c.execute('SELECT 1 FROM settings WHERE k=?', (key,)).fetchone()
    if r:
        c.execute('UPDATE settings SET v=? WHERE k=?', (val, key))
    else:
        c.execute('INSERT INTO settings(k,v) VALUES(?,?)', (key, val))


def lead_remind_last(c, user=''):
    return _remind_last(c, _rk('lead_remind_at', user))


def lead_remind_ack(c, user='', when=None):
    _remind_ack(c, _rk('lead_remind_at', user), when)

# ===== 客户维度：业务员自己名下客户「没看过 / 没跟进」提醒 =====
CUST_REMIND_DAYS = 3     # 最后活动超过 3 天
CUST_DEAL_TBLS = ('opportunities', 'quotes', 'projects', 'contracts')


def cust_last_activity(c, cid, row):
    """客户最后活动时间 = max(客户 created/updated, 名下机会点/报价/项目/合同的 updated)"""
    best = [(row.get('updated') or ''), (row.get('created') or '')]
    for t in CUST_DEAL_TBLS:
        try:
            r = c.execute('SELECT MAX(updated) FROM %s WHERE customer_id=?' % t, (cid,)).fetchone()
            if r and r[0]:
                best.append(str(r[0]))
        except Exception:
            pass
    best = [x for x in best if x]
    if not best:
        return ''
    return max(best)


def cust_remind_due(c, user):
    """业务员自己名下客户：没看过 或 名下没有任何跟进记录，且最后活动 >= 3 天"""
    now = datetime.now()
    out = []
    for r in c.execute('SELECT * FROM customers ORDER BY id').fetchall():
        d = row2dict(r)
        if (d.get('owner') or '') != user:
            continue
        cid = d.get('id')
        acts = 0
        for t in CUST_DEAL_TBLS:
            try:
                acts += c.execute('SELECT COUNT(*) FROM %s WHERE customer_id=?' % t, (cid,)).fetchone()[0]
            except Exception:
                pass
        viewed = (d.get('viewed_at') or '').strip()
        unviewed = (viewed == '')
        unfollowed = (acts == 0)
        if not (unviewed or unfollowed):
            continue
        la = cust_last_activity(c, cid, d)
        days = 999
        try:
            if la:
                try:
                    ld = datetime.strptime(la[:16], '%Y-%m-%d %H:%M')
                except Exception:
                    ld = datetime.strptime(la[:10], '%Y-%m-%d')
                days = (now - ld).days
        except Exception:
            days = 999
        if days < CUST_REMIND_DAYS:
            continue
        out.append({'id': cid, 'code': d.get('code'), 'name': d.get('name_en') or d.get('name_local'),
                    'country': d.get('country'), 'grade': d.get('grade'), 'owner': d.get('owner'),
                    'days': days, 'unviewed': unviewed, 'unfollowed': unfollowed,
                    'acts': acts, 'last_activity': la, 'viewed_at': viewed})
    out.sort(key=lambda x: -x['days'])
    return out


def opp_last_activity(c, oid, row):
    """机会点最后活动 = max(机会点 updated, 最近一次评审 created)"""
    best = [(row.get('updated') or ''), (row.get('created') or '')]
    try:
        r = c.execute('SELECT MAX(created) FROM reviews WHERE opp_id=?', (oid,)).fetchone()
        if r and r[0]:
            best.append(str(r[0]))
    except Exception:
        pass
    best = [x for x in best if x]
    if not best:
        return ''
    return max(best)


def opp_remind_due(c, user, all_flag=False):
    """机会池：未退回的机会点，最后活动 >= 3 天没动（熊丽君看全池，业务员看自己名下）"""
    now = datetime.now()
    out = []
    for r in c.execute('SELECT * FROM opportunities ORDER BY id').fetchall():
        d = row2dict(r)
        if (d.get('ret') or '').strip() == '1':
            continue
        if not all_flag and (d.get('owner') or '') != user:
            continue
        oid = d.get('id')
        la = opp_last_activity(c, oid, d)
        days = 999
        try:
            if la:
                try:
                    ld = datetime.strptime(la[:16], '%Y-%m-%d %H:%M')
                except Exception:
                    ld = datetime.strptime(la[:10], '%Y-%m-%d')
                days = (now - ld).days
        except Exception:
            days = 999
        if days < CUST_REMIND_DAYS:
            continue
        seen = (d.get('seen') or '').strip()
        try:
            nrev = c.execute('SELECT COUNT(*) FROM reviews WHERE opp_id=?', (oid,)).fetchone()[0]
        except Exception:
            nrev = 0
        out.append({'id': oid, 'no': d.get('opp_no'), 'title': d.get('title'),
                    'country': d.get('country'), 'grade': d.get('grade') or '',
                    'amount': d.get('amount'), 'currency': d.get('currency'),
                    'owner': d.get('owner'), 'days': days, 'unseen': (seen == ''),
                    'reviews': nrev, 'last_activity': la})
    out.sort(key=lambda x: -x['days'])
    return out


def opp_remind_last(c, user=''):
    return _remind_last(c, _rk('opp_remind_at', user))


def opp_remind_ack(c, user='', when=None):
    _remind_ack(c, _rk('opp_remind_at', user), when)


def cust_remind_last(c, user=''):
    return _remind_last(c, _rk('cust_remind_at', user))


def cust_remind_ack(c, user='', when=None):
    _remind_ack(c, _rk('cust_remind_at', user), when)
QUOTE_FIN = '夏丽珍'
QUOTE_MARK = ('夏丽珍', '张伟')

# ============ 报价单：币种 / 汇率 / 毛利率 / 审批 ============
Q_MGR = ('熊丽君', '张伟')          # 能提交、能保存的人
Q_FINAL = ('张伟',)                # 只能终审的人
MIN_MARGIN_DEF = 15.0              # 最低毛利率默认 15%，可在系统设置改

CCY_BY_COUNTRY = {
    '乌兹别克斯坦': 'USD', '哈萨克斯坦': 'USD', '吉尔吉斯斯坦': 'USD', '塔吉克斯坦': 'USD',
    '土库曼斯坦': 'USD', '阿塞拜疆': 'USD', '俄罗斯': 'USD', '土耳其': 'EUR',
    '阿联酋': 'USD', '沙特': 'USD', '肯尼亚': 'USD', '越南': 'USD', '印尼': 'USD',
}

Q_DRAFT, Q_REVIEW, Q_FINAL_WAIT, Q_EFFECT_WAIT, Q_DONE, Q_REJECT = '草稿', '待复核', '待终审', '待生效', '已生效', '已驳回'

def _f(x, d=None):
    try:
        if x is None or x == '':
            return d
        return float(x)
    except Exception:
        return d

def latest_rates(c):
    d = {}
    try:
        rows = c.execute("SELECT pair, rate, rdate, note FROM rates ORDER BY rdate DESC, id DESC").fetchall()
    except Exception:
        return d
    for r in rows:
        p = (r['pair'] or '').strip().upper()
        if p and p not in d:
            d[p] = {'rate': _f(r['rate'], 0), 'date': r['rdate'] or '', 'note': r['note'] or ''}
    return d

def rate_to_cny(ccy, pairs):
    """返回 (1 外币 = ? CNY, 用的是哪个牌价, 牌价信息)"""
    ccy = (ccy or 'USD').strip().upper()
    if ccy == 'CNY':
        return 1.0, 'CNY', {'rate': 1, 'date': '', 'note': '人民币'}
    p1 = ccy + '/CNY'
    if p1 in pairs and pairs[p1]['rate']:
        return pairs[p1]['rate'], p1, pairs[p1]
    p2 = 'USD/' + ccy
    if p2 in pairs and pairs[p2]['rate'] and pairs.get('USD/CNY', {}).get('rate'):
        return pairs['USD/CNY']['rate'] / pairs[p2]['rate'], 'USD/CNY ÷ ' + p2, pairs['USD/CNY']
    return None, '', {}

def get_min_margin(c):
    try:
        r = c.execute("SELECT v FROM settings WHERE k='min_margin'").fetchone()
        if r and r['v'] not in (None, ''):
            return _f(r['v'], MIN_MARGIN_DEF) or MIN_MARGIN_DEF
    except Exception:
        pass
    return MIN_MARGIN_DEF

def set_min_margin(c, v):
    val = '%.2f' % float(v)
    r = c.execute("SELECT 1 FROM settings WHERE k='min_margin'").fetchone()
    if r:
        c.execute("UPDATE settings SET v=? WHERE k='min_margin'", (val,))
    else:
        c.execute("INSERT INTO settings (k, v) VALUES ('min_margin', ?)", (val,))
    return val

def quote_calc_row(c, row):
    """给一行报价单补上 rate / margin / 是否达标（供前端和校验共用）"""
    amt = _f(row.get('amount'), 0) or 0
    cost = _f(row.get('cost'), None)
    if amt > 0 and cost is not None:
        row['margin'] = round((amt - cost) / amt * 100.0, 2)
    mm = get_min_margin(c)
    mg = _f(row.get('margin'), None)
    row['min_margin'] = mm
    if mg is None:
        row['margin_ok'] = ''
    else:
        row['margin_ok'] = '1' if mg >= mm else '0'
    return row

def qnum(x):
    """金额清洗：1,500,000 / ¥120000 / 1 200 000 都能认"""
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x)
    for ch in (',', '，', ' ', '\u00a0', '\u00a5', '$', '\u20ac', '\uffe5', '元'):
        s = s.replace(ch, '')
    s = s.strip()
    if s == '':
        return None
    try:
        return float(s)
    except Exception:
        return None

def quote_prepare(c, data, user, rid=None):
    """保存前：算汇率、算毛利率、按角色锁状态。返回 (err, code) 或 (None, 200)"""
    if user == QUOTE_FIN:
        return {'ok': False,
                'error': '财务对报价单只有「查看 + 标记」权限，金额和毛利率不能改；'
                         '觉得不合适请用「标记」，业务员会看到。'}, 403
    for _k in ('amount', 'cost'):
        if _k in data and data[_k] not in (None, ''):
            _v = qnum(data[_k])
            if _v is not None:
                data[_k] = _v
    if 'cost' in data and data['cost'] not in (None, ''):
        _hasitem = 0
        try:
            if rid:
                _hr = c.execute('SELECT COUNT(*) AS n FROM quote_items WHERE quote_id=?', (rid,)).fetchone()
                _hasitem = int(_hr['n'] or 0) if _hr else 0
        except Exception:
            _hasitem = 0
        if not _hasitem:
            data['cost_manual'] = data['cost']
    old = None
    if rid:
        old = c.execute('SELECT * FROM quotes WHERE id=?', (rid,)).fetchone()
        old = dict(old) if old else None
    cur = (data.get('currency') or (old or {}).get('currency') or 'USD').strip().upper()
    if data.get('currency'):
        pairs = latest_rates(c)
        rt, pair, info = rate_to_cny(cur, pairs)
        if rt:
            data['rate'] = ('%.6f' % rt).rstrip('0').rstrip('.')
            data['rate_ccy'] = pair
    # 毛利率：服务端自己算，不听前端的
    amt = _f(data.get('amount'), _f((old or {}).get('amount'), 0)) or 0
    cost = _f(data.get('cost'), _f((old or {}).get('cost'), None))
    if amt > 0 and cost is not None:
        data['margin'] = ('%.2f' % ((amt - cost) / amt * 100.0))
    # 角色与状态
    st = ((old or {}).get('appr') or '').strip() or Q_DRAFT
    if user not in Q_MGR:
        for k in ('appr', 'appr_note', 'appr_log', 'submit_by', 'submit_at'):
            data.pop(k, None)
        if old and st not in (Q_DRAFT, Q_REJECT):
            return {'ok': False, 'error': '这张报价单已经进入审批（%s），业务员不能再改；要改请找熊丽君' % st}, 403
        data['appr'] = Q_DRAFT
    else:
        if not (data.get('appr') or '').strip():
            data['appr'] = st if old else Q_DRAFT
        if old and st == Q_DONE and user != '张伟':
            return {'ok': False, 'error': '这张报价单已经生效，不能再改（要改请找张伟）'}, 403
    return None, 200

def quote_appr(c, qid, action, note, user):
    """审批流转。返回 (err, code) 或 (None, 200)"""
    r = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
    if not r:
        return {'ok': False, 'error': '报价单不存在'}, 404
    r = dict(r)
    st = (r.get('appr') or '').strip() or Q_DRAFT
    mg = _f(r.get('margin'), None)
    mm = get_min_margin(c)
    low = (mg is not None and mg < mm)
    note = (note or '').strip()
    ts = nowstr()
    if user not in Q_MGR:
        return {'ok': False, 'error': '只有熊丽君和张伟可以提交 / 审批报价单'}, 403

    def nxt(ns, txt):
        lg = (r.get('appr_log') or '') + '[%s] %s %s%s\n' % (ts, user, txt, ('（' + note + '）') if note else '')
        c.execute('UPDATE quotes SET appr=?, appr_note=?, appr_log=?, updated=? WHERE id=?',
                  (ns, (note if ns == Q_REJECT else ''), lg, ts, qid))
        return None, 200

    if action == 'submit':
        if st not in (Q_DRAFT, Q_REJECT):
            return {'ok': False, 'error': '当前是「%s」，不能提交' % st}, 400
        if low and user != '张伟':
            return {'ok': False, 'error': '毛利率 %.2f%%，低于最低 %.2f%%，这张单要总经理特批（请让张伟提交）' % (mg, mm)}, 403
        c.execute('UPDATE quotes SET submit_by=?, submit_at=? WHERE id=?', (user, ts, qid))
        return nxt(Q_REVIEW, '提交审批' + ('·总经理特批' if low else ''))
    if action == 'review':
        if st != Q_REVIEW:
            return {'ok': False, 'error': '当前是「%s」，不能复核' % st}, 400
        if low and user != '张伟':
            return {'ok': False, 'error': '毛利率 %.2f%% 低于最低 %.2f%%，需张伟终审，不能由你复核通过' % (mg, mm)}, 403
        return nxt(Q_FINAL_WAIT, '复核通过，送张伟终审')
    if action == 'final':
        if user != '张伟':
            return {'ok': False, 'error': '终审只有张伟可以做'}, 403
        if st not in (Q_REVIEW, Q_FINAL_WAIT):
            return {'ok': False, 'error': '当前是「%s」，不能终审' % st}, 400
        return nxt(Q_EFFECT_WAIT, '终审通过' + ('·低毛利特批' if low else ''))
    if action == 'effect':
        if user not in ('熊丽君', '张伟'):
            return {'ok': False, 'error': '只有熊丽君可以保存生效'}, 403
        if st != Q_EFFECT_WAIT:
            return {'ok': False, 'error': '当前是「%s」，还不能保存生效' % st}, 400
        return nxt(Q_DONE, '保存生效')
    if action == 'reject':
        if st in (Q_DONE,):
            return {'ok': False, 'error': '已生效的单不能驳回'}, 400
        if not note:
            return {'ok': False, 'error': '驳回要写原因'}, 400
        return nxt(Q_REJECT, '驳回')
    return {'ok': False, 'error': '未知操作'}, 400

def auto_contract(c, qid, user):
    """报价单审批生效 → 自动生成一份「待签」合同（同一报价单只生成一次）"""
    q = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
    if not q:
        return None
    q = dict(q)
    ex = c.execute('SELECT id, contract_no FROM contracts WHERE quote_id=?', (qid,)).fetchone()
    if ex:
        return {'id': ex['id'], 'contract_no': ex['contract_no'], 'created': False}
    ts = nowstr()
    no = next_no(c, 'contracts')
    cur = (q.get('currency') or 'USD').strip() or 'USD'
    name = '合同 · %s' % (q.get('quote_no') or ('报价#%s' % qid))
    d = {'contract_no': no, 'proj_id': q.get('proj_id'), 'customer_id': q.get('customer_id'),
         'name': name, 'amount': q.get('amount'), 'currency': cur,
         'incoterm': q.get('incoterm'), 'pay_term': q.get('pay_term'),
         'credit_days': q.get('credit_days'), 'status': '待签',
         'tax_rate': q.get('tax_rate'),
         'note': '由报价单 %s 审批生效后自动生成' % (q.get('quote_no') or ('#%s' % qid)),
         'quote_id': qid, 'created': ts, 'updated': ts}
    keys = [k for k in d if d[k] is not None]
    cur2 = c.execute('INSERT INTO contracts (%s) VALUES (%s)' % (','.join(keys), ','.join('?' * len(keys))),
                     [d[k] for k in keys])
    rid = cur2.lastrowid
    try:  # 自动算税额/含税总额，保证项目应收、看板口径一致
        ct_sync(c, rid)
    except Exception:
        pass
    log(c, user or '系统', '自动生成', 'contracts#%s' % rid, '%s ← %s' % (no, q.get('quote_no') or qid))
    c.commit()
    return {'id': rid, 'contract_no': no, 'created': True}


# ============ 表结构 ============
TABLES = {
 'customers':   ['code','name_en','name_local','country','city','ctype','source','grade','first_contact','owner','tax_no','addr','website','note',
                  'tz','lang','pay_pref','dest_port','credit_limit',
                  'whatsapp','telegram','fb','ins','linkedin','youtube','tiktok','viewed_at','viewed_by'],
 'leads':       ['lead_no','source','company','country','city','contact','title','phone','email','whatsapp','telegram','fb','ins','linkedin','youtube','tiktok','demand','category','budget','grade','status','first_follow','intent_type','intent_item','last_follow','next_follow','owner','close_reason','note','viewed_at','viewed_by'],
 'opportunities':['opp_no','lead_id','customer_id','title','country','city','ptype','amount','currency','prob','grade','owner','note','auto_lead','seen','ret','ret_at','ret_by'],
 'reviews':     ['review_no','opp_id','step','reviewer','result','comment','rdate'],
 'projects':    ['proj_no','customer_id','title','country','city','amount','currency','owner','sign_date','note'],
 'quotes':      ['quote_no','proj_id','customer_id','amount','currency','qdate','valid_days','incoterm','pay_term','status','note',
                  'credit_days','pay_due',
                  'rate','rate_ccy','ver','cost','margin',
                  'appr','appr_note','appr_log','submit_by','submit_at',
                  'qscope','tax_rate','tax_amt','cost_total','tax_manual','net_amt','net_rate',
                  'fin_flag','fin_note','fin_by','fin_at','cost_manual'],
 'contracts':   ['contract_no','proj_id','customer_id','name','amount','currency','tax_rate','tax_amt','total_amt','sign_date','incoterm','pay_term','credit_days','pay_due','status','note','quote_id'],
 'production':  ['prod_no','proj_id','progress','plan_start','plan_end','due_date','vendor','follow_up','follow_phone','status','note',
                  'qc_req','deliv_place','deliv_mode','ship_mode','ship_dest','freight_by','pack_std','accept_std','spare_parts'],
 'production_items': ['prod_id','product','spec','vendor','qty','unit','supply_date','note'],
 'quote_items': ['quote_id','dept','name','spec','qty','unit','amount','note'],
 'purchases':   ['po_no','proj_id','material','spec','qty','unit','supplier','price','currency','odate','status','note',
                  'tax_rate','tax_amt','total_amt','credit_days','pay_due','paid_amt','pay_status',
                  'auditor','audit_at'],
 'inbounds':    ['in_no','po_id','proj_id','supplier','material','spec','qty','unit','idate','warehouse','handler',
                  'status','note','auditor','audit_at'],
 'outbounds':   ['out_no','proj_id','detail','boxes','odate','status','note','auditor','audit_at'],
 'shipments':   ['ship_no','proj_id','dest','transport','bl_no','etd','eta','status','note',
                  'ctn_no','ctn_type','freight_fwd','docs','auditor','audit_at'],
 'payments':    ['pay_no','proj_id','customer_id','amount','currency','pdate','method','status','note',
                  'due_date','invoice_no','credit_days','auditor','audit_at'],
 'products':    ['code','name','category','spec','unit','price','currency','stock','stock_min','note'],
 'suppliers':   ['code','name','category','contact','phone','email','addr','note'],
 'rates':       ['pair','rate','rdate','note'],
 'payments_out':['pay_no','po_id','amount','currency','pdate','method','invoice_no','status','note','auditor','audit_at'],
}
NUMERIC = {'amount','qty','price','stock','stock_min','progress','boxes','prob','valid_days',
           'rate','cost','margin','credit_limit','credit_days',
           'tax_rate','tax_amt','total_amt','paid_amt','cost_total','net_amt','net_rate'}
MONEY = {'amount','price'}
DATE_F = {'first_contact','first_follow','last_follow','next_follow','qdate','sign_date','plan_start','plan_end',
          'due_date','supply_date','odate','etd','eta','pdate','rdate','pay_due'}
AUTO = {'customers':'code','leads':'lead_no','opportunities':'opp_no','reviews':'review_no',
        'projects':'proj_no','quotes':'quote_no','contracts':'contract_no','production':'prod_no',
        'purchases':'po_no','inbounds':'in_no','outbounds':'out_no','shipments':'ship_no','payments':'pay_no',
        'payments_out':'pay_no','products':'code','suppliers':'code'}
PREFIX = {'customers':'C','leads':'XL','opportunities':'JD','reviews':'PS','projects':'XM',
          'quotes':'BJ','contracts':'HT','production':'SC','purchases':'CG','outbounds':'CK',
          'shipments':'FH','payments':'HK','products':'P','suppliers':'GYS',
          'payments_out':'FK','inbounds':'RK'}
CHILD = {  # 父表 -> (子表, 外键, 中文名)
  'customers': [('opportunities','customer_id','机会点'),('projects','customer_id','项目'),
                ('quotes','customer_id','报价'),('contracts','customer_id','合同'),
                ('payments','customer_id','回款')],
  'leads': [('opportunities','lead_id','机会点')],
  'projects': [('quotes','proj_id','报价'),('contracts','proj_id','合同'),('production','proj_id','生产'),
               ('purchases','proj_id','采购'),('outbounds','proj_id','出库'),('shipments','proj_id','发货'),
               ('payments','proj_id','回款')],
  'opportunities': [('reviews','opp_id','评审')],
  'quotes': [('quote_items','quote_id','成本明细')],
  'production': [('production_items','prod_id','产品明细')],
  'purchases': [('payments_out','po_id','付款单')],
}

def today():
    return date.today().isoformat()

def nowstr():
    return datetime.now().strftime('%Y-%m-%d %H:%M')

def usd(amount, cur):
    try:
        return round(float(amount or 0) * FX.get(cur or 'USD', 1.0), 2)
    except Exception:
        return 0.0

# ============ 数据库 ============
SESS = {}
OPEN_GET = ('/', '/index.html', '/favicon.ico', '/api/login_users', '/api/me')
OPEN_POST = ('/api/login',)
RO_ALLOW = ('/api/login', '/api/logout', '/api/export', '/api/parse', '/api/contract_parse', '/api/set_pwd', '/api/me', '/api/admin/switch', '/api/rev', '/api/stream', '/api/quote_items')

def _now_ts():
    import time as _t
    return _t.time()

def _h(pwd, salt):
    import hashlib
    return hashlib.pbkdf2_hmac('sha256', (pwd or '').encode('utf-8'),
                               (salt or '').encode('utf-8'), 120000).hex()

def user_has_pwd(uname):
    c = conn()
    try:
        r = c.execute('SELECT pwd_hash FROM users WHERE uname=?', (uname,)).fetchone()
        return bool(r and (r['pwd_hash'] or '').strip())
    except Exception:
        return False
    finally:
        c.close()

def user_row(uname):
    c = conn()
    try:
        r = c.execute('SELECT * FROM users WHERE uname=?', (uname,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()

def conn():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c

def migrate(c):
    for t, fs in TABLES.items():
        try:
            have = set(r[1] for r in c.execute('PRAGMA table_info(%s)' % t).fetchall())
        except Exception:
            continue
        for f in fs:
            if f not in have:
                try:
                    c.execute('ALTER TABLE %s ADD COLUMN %s TEXT' % (t, f))
                except Exception as e:
                    print('migrate skip %s.%s: %s' % (t, f, e))

def init():
    try:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA busy_timeout=20000')
    except Exception:
        pass
    c = conn()
    for t, fs in TABLES.items():
        cols = ['id INTEGER PRIMARY KEY AUTOINCREMENT']
        for f in fs:
            cols.append('%s TEXT' % f)
        cols.append("created TEXT")
        cols.append("updated TEXT")
        c.execute('CREATE TABLE IF NOT EXISTS %s (%s)' % (t, ','.join(cols)))
    c.execute('''CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, user TEXT, action TEXT, target TEXT, detail TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uname TEXT UNIQUE, pwd_hash TEXT, pwd_salt TEXT,
        must_set INTEGER DEFAULT 1, note TEXT,
        last_login TEXT, created TEXT, updated TEXT)''')
    for _r in ROLES:
        try:
            c.execute('INSERT OR IGNORE INTO users (uname, pwd_hash, pwd_salt, must_set, note, created) VALUES (?,?,?,1,?,?)',
                      (_r['uname'], '', '', _r.get('role', ''), nowstr()))
        except Exception:
            pass
    c.execute('''CREATE TABLE IF NOT EXISTS customer_share (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER, grantee TEXT, level TEXT, created TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tbl TEXT, rid INTEGER, name TEXT, size INTEGER, mime TEXT,
        path TEXT, user TEXT, created TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS ix_att ON attachments(tbl,rid)')
    migrate(c)
    c.commit()
    c.close()

def next_no(c, tbl, pre=None):
    """生成单据号：前缀-YYYYMMDD-NNN"""
    pre = pre or PREFIX[tbl]
    d = date.today().strftime('%Y%m%d')
    fld = AUTO[tbl]
    row = c.execute('SELECT COUNT(*) n FROM %s WHERE %s LIKE ?' % (tbl, fld), (pre + '-%',)).fetchone()
    n = (row['n'] or 0) + 1
    while True:
        no = '%s-%s-%03d' % (pre, d, n)
        ex = c.execute('SELECT 1 FROM %s WHERE %s=?' % (tbl, fld), (no,)).fetchone()
        if not ex:
            return no
        n += 1

def log(c, user, action, target, detail):
    c.execute('INSERT INTO logs(ts,user,action,target,detail) VALUES(?,?,?,?,?)',
              (nowstr(), user or '系统', action, target, detail))
    try:
        bump()
    except Exception:
        pass

# ============ 业务计算（全系统唯一口径） ============
def project_finance(c, pid):
    """项目财务：合同额 / 已回款 / 应收余额 / 回款率，全部 USD"""
    ct = c.execute('SELECT COALESCE(SUM(CAST(amount AS REAL)),0) a, currency cur FROM contracts WHERE proj_id=? AND status!="已终止"', (pid,)).fetchone()
    contract_usd = 0.0
    rows = c.execute('SELECT amount,currency FROM contracts WHERE proj_id=? AND status!="已终止"', (pid,)).fetchall()
    for r in rows:
        contract_usd += usd(r['amount'], r['currency'])
    pays = c.execute('SELECT amount,currency FROM payments WHERE proj_id=? AND status!="待确认"', (pid,)).fetchall()
    paid_usd = sum(usd(r['amount'], r['currency']) for r in pays)
    return {
        'contract_usd': round(contract_usd, 2),
        'paid_usd': round(paid_usd, 2),
        'due_usd': round(contract_usd - paid_usd, 2),
        'rate': round(paid_usd / contract_usd * 100, 1) if contract_usd > 0 else 0.0,
    }

def project_stage(c, pid):
    """阶段由单据自动推进 —— 人不填，系统算"""
    def has(tbl, cond=''):
        r = c.execute('SELECT COUNT(*) n FROM %s WHERE proj_id=? %s' % (tbl, cond), (pid,)).fetchone()
        return (r['n'] or 0) > 0
    fin = project_finance(c, pid)
    if fin['contract_usd'] > 0 and fin['due_usd'] <= 0.01 and fin['paid_usd'] > 0:
        return '完成'
    if has('payments', "AND status!='待确认'"):
        return '回款'
    if has('shipments', "AND status IN ('已报关','在途','已到港','已签收')"):
        return '发货'
    if has('outbounds'):
        return '仓储'
    if has('purchases'):
        return '采购'
    if has('production'):
        return '生产'
    if has('contracts', "AND status!='已终止'"):
        return '合同'
    if has('quotes'):
        return '报价'
    return '立项'

def lead_status_auto(c, lid):
    # 已退回线索池的机会点不算「转机会点」
    r = c.execute("SELECT COUNT(*) n FROM opportunities WHERE lead_id=? AND COALESCE(ret,'')<>'1'",
                  (lid,)).fetchone()
    if (r['n'] or 0) > 0:
        return '转机会点'
    return None

# ============ 客户行级权限（2026-11-27 泡姐定，可在设置页改） ============
# 默认：看全部客户 = 张伟 / 熊丽君 / 高振永；能改全部 = 张伟 / 熊丽君；业务员只能共享给熊丽君
DEF_SEE_ALL = ['张伟', '熊丽君', '高振永']
DEF_FULL = ['张伟', '熊丽君']
DEF_SHARE_TO = ['熊丽君']
PERM_KEYS = ('perm_see_all', 'perm_full', 'perm_share_to')

CONTRACT_SEE_ALL_DEF = ['张伟', '熊丽君', '夏丽珍']   # 能看全部合同的人（可在设置页改）


def contract_see_all(c):
    try:
        r = c.execute('SELECT v FROM settings WHERE k=?', ('perm_contract_see_all',)).fetchone()
        if r and r['v']:
            v = json.loads(r['v'])
            if isinstance(v, list):
                out = [str(x).strip() for x in v if str(x).strip()]
                if out:
                    return out
    except Exception:
        pass
    return list(CONTRACT_SEE_ALL_DEF)


def contract_visible_customer_ids(c, user):
    """合同口径的「自己的客户」：owner=我 或 共享给我（不因能看全部客户而放大）"""
    ids = set()
    if not user:
        return ids
    try:
        for x in c.execute('SELECT id FROM customers WHERE owner=?', (user,)).fetchall():
            ids.add(int(x[0]))
    except Exception:
        pass
    try:
        for x in c.execute('SELECT customer_id FROM customer_share WHERE grantee=?', (user,)).fetchall():
            ids.add(int(x[0]))
    except Exception:
        pass
    return ids


def can_see_contract(c, rid, user):
    """合同可见性：名单内看全部；其他人只看自己客户（含共享给自己）的合同"""
    if not user:
        return False
    if user in contract_see_all(c):
        return True
    r = c.execute('SELECT customer_id FROM contracts WHERE id=?', (rid,)).fetchone()
    if not r:
        return False
    cid = r['customer_id']
    if not cid:
        return False
    return int(cid) in contract_visible_customer_ids(c, user)


def get_perm(c):
    """返回 (see_all, full, share_to) 三个 list；读 settings 表，没配就用默认"""
    def g(k, dflt):
        try:
            r = c.execute('SELECT v FROM settings WHERE k=?', (k,)).fetchone()
            if r and r['v']:
                v = json.loads(r['v'])
                if isinstance(v, list):
                    return [str(x) for x in v if str(x).strip()]
        except Exception:
            pass
        return list(dflt)
    sa = g('perm_see_all', DEF_SEE_ALL)
    fl = g('perm_full', DEF_FULL)
    st = g('perm_share_to', DEF_SHARE_TO)
    # full 里的人必须在 see_all 里（否则改不了看不到）
    for u in fl:
        if u not in sa: sa.append(u)
    return sa, fl, st

def set_perm(c, see_all, full, share_to):
    for k, v in (('perm_see_all', see_all), ('perm_full', full), ('perm_share_to', share_to)):
        val = json.dumps(v, ensure_ascii=False)
        r = c.execute('SELECT 1 FROM settings WHERE k=?', (k,)).fetchone()
        if r: c.execute('UPDATE settings SET v=? WHERE k=?', (val, k))
        else: c.execute('INSERT INTO settings (k, v) VALUES (?, ?)', (k, val))

def can_edit_perm(c, user):
    """谁能改「客户权限」三组名单：总经理（*）或「能改全部客户」名单里的人"""
    me = next((x for x in ROLES if x['uname'] == user), None)
    if me and '*' in (me.get('perms') or []):
        return True
    try:
        return user in get_perm(c)[1]
    except Exception:
        return False


def _owner_of(c, cid):
    try:
        r = c.execute('SELECT owner FROM customers WHERE id=?', (cid,)).fetchone()
        return (r['owner'] or '') if r else ''
    except Exception:
        return ''

def can_see_customer(c, cid, user):
    if not user: return False
    if user in get_perm(c)[0]: return True
    if _owner_of(c, cid) == user: return True
    try:
        r = c.execute('SELECT 1 FROM customer_share WHERE customer_id=? AND grantee=?',
                      (cid, user)).fetchone()
        return bool(r)
    except Exception:
        return False

def can_edit_customer(c, cid, user):
    if not user: return False
    if user in get_perm(c)[1]: return True
    if _owner_of(c, cid) == user: return True
    try:
        r = c.execute("SELECT 1 FROM customer_share WHERE customer_id=? AND grantee=? AND level='write'",
                      (cid, user)).fetchone()
        return bool(r)
    except Exception:
        return False

def can_share_customer(c, cid, user):
    """能不能改这条客户的共享名单：全权人随意；业务员只能共享自己的客户给指定的人"""
    if not user: return False
    if user in get_perm(c)[1]: return True
    return _owner_of(c, cid) == user

def share_targets_for(c, cid, user):
    """当前用户能把这条客户共享给谁"""
    sa, fl, st = get_perm(c)
    if user in fl:
        return [x['uname'] for x in ROLES]
    if _owner_of(c, cid) == user:
        return list(st)
    return []

# ============ 通用 CRUD ============
def row2dict(r):
    return {k: r[k] for k in r.keys()}

# ============ 一键导出（Excel / Word / PDF） ============
EX_LIMIT = {'xlsx': 20000, 'docx': 5000, 'pdf': 3000}

def _ex_text(v):
    if v is None: return ''
    if isinstance(v, bool): return '是' if v else '否'
    if isinstance(v, (int, float)): return v
    s = str(v).strip()
    if s in ('None', 'null', 'undefined'): return ''
    return s

def _ex_xlsx(rows, cols, title, note=''):
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook(); ws = wb.active
    safe = ''.join(ch for ch in (title or '数据') if ch not in '\\/:*?[]')[:28]
    ws.title = safe or '数据'
    hdr = [c['t'] for c in cols]
    ws.append(hdr)
    for r in rows:
        ws.append([_ex_text(r.get(c['k'])) for c in cols])
    thin = Side(style='thin', color='D9D9D9')
    bd = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i in range(1, len(hdr) + 1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color='FFFFFF', size=10, name='微软雅黑')
        cell.fill = PatternFill('solid', fgColor='1F4E79')
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = bd
    ws.row_dimensions[1].height = 26
    for i, c in enumerate(cols, 1):
        mx = len(str(c['t'])) * 2.1
        for r in rows[:300]:
            L = len(str(_ex_text(r.get(c['k']))))
            if L > mx: mx = L
        ws.column_dimensions[get_column_letter(i)].width = min(max(mx * 1.25, 9), 42)
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(hdr)):
        for cell in row:
            cell.font = Font(size=10, name='微软雅黑')
            cell.alignment = Alignment(vertical='center')
            cell.border = bd
    ws.freeze_panes = 'A2'
    if note:
        ws2 = wb.create_sheet('说明')
        ws2['A1'] = note
        ws2.column_dimensions['A'].width = 100
    bio = BytesIO(); wb.save(bio); return bio.getvalue()

def _ex_docx(rows, cols, title, note=''):
    from io import BytesIO
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.section import WD_ORIENT
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    doc = Document()
    st = doc.styles['Normal']
    st.font.name = '微软雅黑'
    st.font.size = Pt(9)
    st.element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(29.7), Cm(21.0)
    sec.left_margin = sec.right_margin = Cm(1.2)
    sec.top_margin = sec.bottom_margin = Cm(1.2)
    h = doc.add_paragraph()
    run = h.add_run(title or '数据导出')
    run.font.size = Pt(15); run.font.bold = True
    run.font.name = '微软雅黑'
    run._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    sub = doc.add_paragraph()
    r2 = sub.add_run(note or '')
    r2.font.size = Pt(8); r2.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
    r2.font.name = '微软雅黑'
    r2._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    t = doc.add_table(rows=1, cols=len(cols))
    t.style = 'Table Grid'
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = t.rows[0].cells
    for i, c in enumerate(cols):
        hdr[i].text = ''
        p = hdr[i].paragraphs[0]
        rr = p.add_run(str(c['t']))
        rr.font.bold = True; rr.font.size = Pt(8.5); rr.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        rr.font.name = '微软雅黑'
        rr._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
        tcPr = hdr[i]._tc.get_or_add_tcPr()
        shd = OxmlElement('w:shd'); shd.set(qn('w:fill'), '1F4E79')
        tcPr.append(shd)
    for r in rows:
        cells = t.add_row().cells
        for i, c in enumerate(cols):
            cells[i].text = ''
            p = cells[i].paragraphs[0]
            rr = p.add_run(str(_ex_text(r.get(c['k']))))
            rr.font.size = Pt(8)
            rr.font.name = '微软雅黑'
            rr._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    bio = BytesIO(); doc.save(bio); return bio.getvalue()

CJK_FONT_CACHE = {'name': None}


def _reg_cn_font():
    """跨平台中文字体：Windows 用 msyh/simhei，Linux 用 Noto/WQY，最后兜底 reportlab 内置 STSong。
    返回可用字体名，任何情况下都不抛异常（导 PDF 不会因为缺字体而 500）。"""
    if CJK_FONT_CACHE['name']:
        return CJK_FONT_CACHE['name']
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    cands = []
    envp = os.environ.get('LTC_FONT') or ''
    if envp:
        cands.append((envp, 0))
    if os.name == 'nt':
        wd = os.environ.get('WINDIR') or r'C:\Windows'
        cands += [(os.path.join(wd, 'Fonts', 'msyh.ttc'), 0),
                  (os.path.join(wd, 'Fonts', 'msyhbd.ttc'), 0),
                  (os.path.join(wd, 'Fonts', 'simhei.ttf'), None),
                  (os.path.join(wd, 'Fonts', 'simsun.ttc'), 0)]
    else:
        cands += [('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 2),
                  ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 0),
                  ('/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc', 2),
                  ('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc', 0),
                  ('/usr/share/fonts/truetype/wqy/wqy-microhei.ttc', 0),
                  ('/usr/share/fonts/truetype/arphic/uming.ttc', 0),
                  ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', None),
                  ('/System/Library/Fonts/PingFang.ttc', 0)]
    for fp, idx in cands:
        try:
            if not fp or not os.path.exists(fp):
                continue
            if idx is None:
                pdfmetrics.registerFont(TTFont('CN', fp))
            else:
                pdfmetrics.registerFont(TTFont('CN', fp, subfontIndex=idx))
            CJK_FONT_CACHE['name'] = 'CN'
            return 'CN'
        except Exception:
            continue
    try:
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        CJK_FONT_CACHE['name'] = 'STSong-Light'
        return 'STSong-Light'
    except Exception:
        pass
    CJK_FONT_CACHE['name'] = 'Helvetica'
    return 'Helvetica'


def _ex_pdf(rows, cols, title, note=''):
    from io import BytesIO
    from xml.sax.saxutils import escape as _xe
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    _fn = _reg_cn_font()
    from reportlab.lib.pagesizes import A3
    _n = len(cols)
    _ps = landscape(A3) if _n > 15 else landscape(A4)
    _fs = 7.6 if _n <= 10 else (6.8 if _n <= 16 else (6.2 if _n <= 22 else 5.6))
    _ld = _fs + 2.6
    bio = BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=_ps, leftMargin=12, rightMargin=12,
                            topMargin=12, bottomMargin=12)
    stT = ParagraphStyle('t', fontName=_fn, fontSize=15, leading=20)
    stN = ParagraphStyle('n', fontName=_fn, fontSize=8, leading=11, textColor=colors.HexColor('#808080'))
    stH = ParagraphStyle('h', fontName=_fn, fontSize=min(_fs + 0.6, 8.5), leading=_ld,
                         textColor=colors.white, wordWrap='CJK')
    stC = ParagraphStyle('c', fontName=_fn, fontSize=_fs, leading=_ld, wordWrap='CJK')
    flow = [Paragraph(_xe(title or '数据导出'), stT)]
    if note: flow += [Paragraph(_xe(note), stN)]
    flow += [Spacer(1, 6)]
    avail = _ps[0] - 24

    def _tw(s):
        w = 0.0
        for ch in str(s):
            w += (_fs * 1.06) if ord(ch) > 127 else (_fs * 0.56)
        return w

    weights = []
    for c in cols:
        h = _tw(c['t'])
        dmax = 0.0
        for r in rows[:300]:
            L = _tw(str(_ex_text(r.get(c['k'])))[:40])
            if L > dmax: dmax = L
        weights.append(max(h, min(dmax, h * 3.2)))
    tot = sum(weights) or 1
    if tot <= avail:
        cw = [w * avail / tot for w in weights]
    else:
        cw = [max(w * avail / tot, _tw(c['t']) * 0.99) for w, c in zip(weights, cols)]
        s2 = sum(cw) or 1
        cw = [x * avail / s2 for x in cw]
    data = [[Paragraph(_xe(str(c['t'])), stH) for c in cols]]
    for r in rows:
        data.append([Paragraph(_xe(str(_ex_text(r.get(c['k'])))), stC) for c in cols])
    tb = Table(data, colWidths=cw, repeatRows=1)
    tb.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1F4E79')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#BFBFBF')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F7F9FB')]),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    flow.append(tb)
    doc.build(flow)
    return bio.getvalue()

EX_REF = {'customer_id': ('customers', 'name_en'), 'lead_id': ('leads', 'company'),
          'proj_id': ('projects', 'title'), 'po_id': ('purchases', 'po_no'),
          'quote_id': ('quotes', 'quote_no'), 'contract_id': ('contracts', 'contract_no'),
          'supplier_id': ('suppliers', 'name')}

def _ex_resolve(c, rows):
    """把 *_id 换成看得懂的名字（客户名/项目名/单号）"""
    for k, tf in EX_REF.items():
        t, f = tf
        ids = set()
        for r in rows:
            v = r.get(k)
            if v in (None, '', 0, '0'): continue
            try: ids.add(int(v))
            except Exception: pass
        if not ids: continue
        m = {}
        try:
            q = 'SELECT id, %s v FROM %s WHERE id IN (%s)' % (f, t, ','.join('?' * len(ids)))
            for x in c.execute(q, tuple(ids)).fetchall():
                m[int(x['id'])] = x['v']
        except Exception:
            continue
        for r in rows:
            v = r.get(k)
            if v in (None, '', 0, '0'): continue
            try:
                r[k] = m.get(int(v), v)
            except Exception:
                pass

def build_export(tbl, rows, cols, title, fmt):
    from datetime import datetime as _dt
    lim = EX_LIMIT.get(fmt, 5000)
    cut = len(rows) > lim
    if cut: rows = rows[:lim]
    note = '导出时间：%s　共 %d 条' % (_dt.now().strftime('%Y-%m-%d %H:%M'), len(rows))
    if cut: note += '（超过 %d 条已截断，请加搜索条件后再导）' % lim
    if fmt == 'xlsx': body = _ex_xlsx(rows, cols, title, note); ext = 'xlsx'
    elif fmt == 'docx': body = _ex_docx(rows, cols, title, note); ext = 'docx'
    else: body = _ex_pdf(rows, cols, title, note); ext = 'pdf'
    fname = '%s_%s.%s' % ((title or tbl), _dt.now().strftime('%Y%m%d_%H%M'), ext)
    return body, fname

def list_rows(c, tbl, q='', user=None):
    rows = c.execute('SELECT * FROM %s ORDER BY id DESC LIMIT 800' % tbl).fetchall()
    out = [row2dict(r) for r in rows]
    # 机会池：已退回线索池的不再显示
    if tbl == 'opportunities':
        out = [r for r in out if str(r.get('ret') or '') != '1']
    # 对内报价：只有白名单能看（含成本/税费）
    if tbl == 'quotes' and user and user not in QUOTE_IN_ALLOW:
        out = [r for r in out if (r.get('qscope') or '') != '对内']
    # 客户：行级过滤（谁的客户谁看；张伟/熊丽君/高振永看全部）
    if tbl == 'customers' and user and user not in get_perm(c)[0]:
        owned = [r['id'] for r in out if (r.get('owner') or '') == user]
        try:
            shared = [x['customer_id'] for x in c.execute('SELECT customer_id FROM customer_share WHERE grantee=?', (user,)).fetchall()]
        except Exception:
            shared = []
        allow = set(owned) | set(shared)
        out = [r for r in out if r.get('id') in allow]
    if tbl == 'projects' and user and user not in get_perm(c)[0]:
        out = [r for r in out if can_see_customer(c, r.get('customer_id'), user)]
    try:
        _ac = {}
        for _x in c.execute('SELECT rid, COUNT(*) n FROM attachments WHERE tbl=? GROUP BY rid', (tbl,)).fetchall():
            _ac[int(_x['rid'])] = _x['n']
        for _r in out:
            _r['_att'] = _ac.get(int(_r['id']), 0)
    except Exception:
        pass
    if q:
        ql = q.lower()
        out = [r for r in out if any(ql in str(v).lower() for v in r.values())]
    if tbl == 'leads':
        for r in out:
            st = lead_status_auto(c, r['id'])
            if st: r['status'] = st
    if tbl == 'quotes':
        try:
            _cm = {}
            for _x in c.execute('SELECT id, country, city FROM customers').fetchall():
                _cm[int(_x['id'])] = _x
            for r in out:
                _c = _cm.get(int(r.get('customer_id') or 0))
                r['_country'] = ((_c['country'] if _c else '') or '').strip()
                r['_city'] = ((_c['city'] if _c else '') or '').strip()
        except Exception:
            pass
    if tbl == 'production':
        try:
            _it = {}
            for _x in c.execute('SELECT prod_id, product, qty, unit FROM production_items ORDER BY id').fetchall():
                _it.setdefault(int(_x['prod_id'] or 0), []).append(_x)
            for r in out:
                its = _it.get(int(r['id']), [])
                r['_icnt'] = len(its)
                r['_ifirst'] = (its[0]['product'] if its else '') or ''
                _q = 0.0
                for x in its:
                    try:
                        _q += float(str(x['qty'] or 0).replace(',', ''))
                    except Exception:
                        pass
                r['_iqty'] = round(_q, 4)
                r['_iunit'] = (its[0]['unit'] if its else '') or ''
        except Exception:
            pass
    if tbl == 'contracts':
        if user and user not in contract_see_all(c):
            _ok = contract_visible_customer_ids(c, user)
            out = [r for r in out if int(r.get('customer_id') or 0) in _ok]
        try:
            _qm = {}
            for _x in c.execute('SELECT id, quote_no FROM quotes').fetchall():
                _qm[int(_x['id'])] = _x['quote_no']
            for r in out:
                r['_qno'] = _qm.get(int(r.get('quote_id') or 0), '') or ''
        except Exception:
            pass
    if tbl == 'projects':
        for r in out:
            fin = project_finance(c, r['id'])
            r['stage'] = project_stage(c, r['id'])
            r['amount_usd'] = fin['contract_usd']
            r['paid_usd'] = fin['paid_usd']
            r['due_usd'] = fin['due_usd']
            r['rate'] = fin['rate']
    if tbl == 'payments':
        for r in out:
            p = c.execute('SELECT proj_no FROM projects WHERE id=?', (r['proj_id'],)).fetchone()
            r['proj_no'] = p['proj_no'] if p else ''
    if tbl in ('quotes','contracts','production','purchases','inbounds','outbounds','shipments'):
        for r in out:
            p = c.execute('SELECT proj_no, title FROM projects WHERE id=?', (r['proj_id'],)).fetchone()
            r['proj_no'] = p['proj_no'] if p else ''
            r['proj_name'] = ((p['title'] or '') if p else '')
            if tbl == 'inbounds':
                try:
                    _po = c.execute('SELECT po_no, supplier FROM purchases WHERE id=?', (r.get('po_id') or 0,)).fetchone()
                    r['po_no'] = (_po['po_no'] if _po else '') or ''
                    if not (r.get('supplier') or '') and _po:
                        r['supplier'] = _po['supplier'] or ''
                except Exception:
                    pass
    if tbl == 'purchases':
        for r in out:
            f = po_finance(c, r['id'])
            if f:
                r['_total'] = f['total']; r['_tax'] = f['tax']; r['_tax_rate'] = f['tax_rate']
                r['_paid'] = f['paid']; r['_unpaid'] = f['unpaid']; r['_pay_st'] = f['status']
                r['tax_rate'] = ('%.2f' % f['tax_rate']) if f['tax_rate'] else ''
                r['total_amt'] = '%.2f' % f['total']
                r['paid_amt'] = '%.2f' % f['paid']
                r['pay_status'] = f['status']
    if tbl == 'contracts':
        for r in out:
            f = ct_finance(c, r['id'])
            if f:
                r['_total'] = f['total']; r['_tax'] = f['tax']; r['_tax_rate'] = f['tax_rate']
    if tbl == 'payments_out':
        for r in out:
            try:
                p = c.execute('''SELECT p.po_no, p.supplier, p.total_amt, p.proj_id,
                                        j.title AS proj_title, j.proj_no AS proj_no,
                                        j.customer_id AS cust_id
                                   FROM purchases p LEFT JOIN projects j ON j.id=p.proj_id
                                  WHERE p.id=?''', (r['po_id'],)).fetchone()
                r['po_no'] = p['po_no'] if p else ''
                r['_po_supplier'] = (p['supplier'] if p else '') or ''
                r['_po_total'] = float(p['total_amt'] or 0) if p else 0.0
                r['_proj_id'] = (p['proj_id'] if p else '') or ''
                r['_proj_no'] = (p['proj_no'] if p else '') or ''
                r['_proj_title'] = (p['proj_title'] if p else '') or ''
                _cid = (p['cust_id'] if p else '') or ''
                r['_cust_id'] = _cid
                _cn, _co = '', ''
                if _cid not in ('', None):
                    q = c.execute('SELECT name_en, name_local, owner FROM customers WHERE id=?', (_cid,)).fetchone()
                    if q:
                        _cn = q['name_en'] or q['name_local'] or ''
                        _co = q['owner'] or ''
                r['_cust_name'] = _cn
                r['_cust_owner'] = _co
            except Exception:
                r['po_no'] = ''
                r['_po_supplier'] = ''
                r['_po_total'] = 0.0
                r['_proj_id'] = ''; r['_proj_no'] = ''; r['_proj_title'] = ''
                r['_cust_id'] = ''; r['_cust_name'] = ''; r['_cust_owner'] = ''
    return out

def clean(tbl, data):
    fs = TABLES[tbl]
    out = {}
    for k, v in (data or {}).items():
        if k in fs:
            if isinstance(v, str): v = v.strip()
            if k in NUMERIC and v not in ('', None):
                try:
                    v = float(v)
                    if v == int(v): v = int(v)
                except Exception:
                    pass
            out[k] = v
    return out

TBL_PERM = {
    'customers': 'customers', 'leads': 'leads', 'opportunities': 'opps', 'reviews': 'reviews',
    'projects': 'projects', 'quotes': 'quotes', 'quote_items': 'quotes', 'contracts': 'contracts',
    'production': 'production', 'production_items': 'production', 'purchases': 'purchases',
    'inbounds': 'purchases', 'outbounds': 'production', 'shipments': 'production',
    'payments': 'payments', 'payments_out': 'payments_out',
    'products': 'db-prod', 'suppliers': 'db-mat', 'rates': 'rates',
}
PERM_LABEL = {
    'customers': '客户', 'leads': '线索池', 'opps': '机会池', 'reviews': '评审中心',
    'projects': '项目中心', 'quotes': '报价单', 'contracts': '合同', 'production': '生产订单',
    'purchases': '采购单', 'payments': '回款单', 'payments_out': '付款单',
    'db-prod': '产品库', 'db-mat': '物料库', 'rates': '汇率',
}

def _has_perm(user, key):
    me = next((x for x in ROLES if x['uname'] == user), None)
    if not me or not key:
        return False
    p = me.get('perms') or []
    return '*' in p or key in p

TBL_LABEL = {'inbounds': '入库单', 'outbounds': '出库单', 'shipments': '发货单'}

# 读/导出要按职责收口的表（客户/线索等参考数据仍放开，避免下拉框拿不到）
GATE_READ = ('quotes', 'quote_items', 'contracts', 'payments', 'payments_out',
             'purchases', 'production', 'production_items', 'inbounds', 'outbounds', 'shipments')

def read_block(user, tbl):
    if tbl not in GATE_READ:
        return None
    return write_block(user, tbl)

def write_block(user, tbl):
    """返回错误 dict 表示没权限；None 表示放行"""
    k = TBL_PERM.get(tbl)
    if not k or _has_perm(user, k):
        return None
    lb = TBL_LABEL.get(tbl) or PERM_LABEL.get(k, k)
    return {'ok': False, 'error': '「%s」不在你的职责范围内，不能新建或修改' % lb}

def create(c, tbl, data, user):
    d = clean(tbl, data)
    if tbl == 'payments_out' and not (d.get('status') or '').strip():
        d['status'] = '待确认'
    d.setdefault('created', nowstr())
    d['updated'] = nowstr()
    if tbl in AUTO and not d.get(AUTO[tbl]):
        if tbl == 'production':
            for _k, _v in PROD_TERMS.items():
                if not (d.get(_k) or '').strip():
                    d[_k] = _v
        if tbl == 'quotes' and (d.get('qscope') or '') == '对内':
            _pj = d.get('proj_id')
            if not _pj:
                raise RuntimeError('对内报价必须关联项目')
            _ex = c.execute("SELECT quote_no FROM quotes WHERE qscope='对内' AND proj_id=?", (_pj,)).fetchone()
            if _ex:
                raise RuntimeError('这个项目已经有对内报价单 %s，请直接编辑那一张' % _ex[0])
        _pre = 'BJD' if (tbl == 'quotes' and (d.get('qscope') or '') == '对内') else None
        d[AUTO[tbl]] = next_no(c, tbl, _pre)
    # 项目自动带出客户信息
    if tbl == 'projects' and d.get('customer_id'):
        cu = c.execute('SELECT name_en,country,city FROM customers WHERE id=?', (d['customer_id'],)).fetchone()
        if cu:
            d.setdefault('title', cu['name_en'])
            if not d.get('country'): d['country'] = cu['country']
            if not d.get('city'): d['city'] = cu['city']
            if not d.get('amount'): d['amount'] = 0
            d.setdefault('currency', 'USD')
    if tbl == 'contracts' and d.get('customer_id') and not (d.get('currency') or '').strip():
        cu = c.execute('SELECT country FROM customers WHERE id=?', (d['customer_id'],)).fetchone()
        if cu:
            d['currency'] = CCY_BY_COUNTRY.get(((cu['country'] or '') or '').strip(), 'USD')
    if tbl == 'opportunities' and d.get('customer_id'):
        cu = c.execute('SELECT name_en,country,city FROM customers WHERE id=?', (d['customer_id'],)).fetchone()
        if cu:
            if not d.get('title'): d['title'] = cu['name_en']
            if not d.get('country'): d['country'] = cu['country']
            if not d.get('city'): d['city'] = cu['city']
    keys = list(d.keys())
    sql = 'INSERT INTO %s (%s) VALUES (%s)' % (tbl, ','.join(keys), ','.join('?' * len(keys)))
    cur = c.execute(sql, [d[k] for k in keys])
    rid = cur.lastrowid
    log(c, user, '新建', '%s#%s' % (tbl, rid), d.get(AUTO.get(tbl, ''), '') or str(d)[:80])
    try:
        if tbl == 'purchases':
            po_sync(c, rid)
        elif tbl == 'contracts':
            ct_sync(c, rid)
        elif tbl == 'payments_out' and d.get('po_id'):
            po_sync(c, d['po_id'])
        elif tbl == 'quotes':
            quote_sync(c, rid)
        elif tbl == 'quote_items' and d.get('quote_id'):
            quote_items_recalc(c, d['quote_id'])
    except Exception as e:
        print('sync skip: %s' % e)
    c.commit()
    return rid

def update(c, tbl, rid, data, user):
    _qold = {}
    if tbl == 'customers' and user and not can_edit_customer(c, rid, user):
        raise RuntimeError('没有权限修改这个客户')
    if tbl == 'quotes' and user:
        _qr = c.execute('SELECT * FROM quotes WHERE id=?', (rid,)).fetchone()
        _qold = row2dict(_qr) if _qr else {}
        _qs = (_qold.get('qscope') or '')
        if user in QUOTE_RO:
            raise RuntimeError('你对报价单只有查看权限')
        if _qs == '对内' and user not in QUOTE_IN_ALLOW:
            raise RuntimeError('没有权限修改对内报价')
    if tbl == 'contracts' and user and not can_see_contract(c, rid, user):
        raise RuntimeError('没有权限修改这份合同')
    d = clean(tbl, data)
    d['updated'] = nowstr()
    if tbl == 'quotes' and d:
        _ns = d.get('qscope', _qold.get('qscope')) or ''
        _np = d.get('proj_id', _qold.get('proj_id'))
        if _ns == '对内' and _np:
            _ex = c.execute("SELECT quote_no FROM quotes WHERE qscope='对内' AND proj_id=? AND id<>?", (_np, rid)).fetchone()
            if _ex:
                raise RuntimeError('这个项目已经有对内报价单 %s，请直接编辑那一张' % _ex[0])
    if tbl == 'contracts' and d.get('customer_id') and not (d.get('currency') or '').strip():
        cu = c.execute('SELECT country FROM customers WHERE id=?', (d['customer_id'],)).fetchone()
        if cu:
            d['currency'] = CCY_BY_COUNTRY.get(((cu['country'] or '') or '').strip(), 'USD')
    if not d: return
    keys = list(d.keys())
    sql = 'UPDATE %s SET %s WHERE id=?' % (tbl, ','.join('%s=?' % k for k in keys))
    c.execute(sql, [d[k] for k in keys] + [rid])
    log(c, user, '修改', '%s#%s' % (tbl, rid), ','.join(keys))
    try:
        if tbl == 'purchases':
            po_sync(c, rid)
        elif tbl == 'contracts':
            ct_sync(c, rid)
        elif tbl == 'quotes':
            quote_sync(c, rid)
        elif tbl == 'quote_items':
            _qi = c.execute('SELECT quote_id FROM quote_items WHERE id=?', (rid,)).fetchone()
            if _qi and _qi['quote_id']:
                quote_items_recalc(c, _qi['quote_id'])
        elif tbl == 'payments_out':
            _x = c.execute('SELECT po_id FROM payments_out WHERE id=?', (rid,)).fetchone()
            if _x and _x['po_id']:
                po_sync(c, _x['po_id'])
    except Exception as e:
        print('sync skip: %s' % e)
    c.commit()

def delete(c, tbl, rid, user):
    if tbl == 'quotes' and user:
        _qr = c.execute('SELECT qscope FROM quotes WHERE id=?', (rid,)).fetchone()
        _qs = ((row2dict(_qr).get('qscope') if _qr else '') or '')
        if user in QUOTE_RO:
            raise RuntimeError('你对报价单只有查看权限')
        if _qs == '对内' and user not in QUOTE_IN_ALLOW:
            raise RuntimeError('没有权限删除对内报价')
    _po = None
    if tbl == 'payments_out':
        try:
            _x = c.execute('SELECT po_id FROM payments_out WHERE id=?', (rid,)).fetchone()
            _po = _x['po_id'] if _x else None
        except Exception:
            _po = None
    if tbl == 'contracts' and user and not can_see_contract(c, rid, user):
        raise RuntimeError('没有权限删除这份合同')
    if tbl == 'customers':
        if user and not can_edit_customer(c, rid, user):
            raise RuntimeError('没有权限删除这个客户')
        try:
            c.execute('DELETE FROM customer_share WHERE customer_id=?', (rid,))
        except Exception:
            pass
    def _qi_after_del(tbl, rid):
        try:
            _qi = c.execute('SELECT quote_id FROM quote_items WHERE id=?', (rid,)).fetchone()
            if _qi and _qi['quote_id']:
                quote_items_recalc(c, _qi['quote_id'])
        except Exception:
            pass
    def _purge_down(tn, tid):
        for ch, fk2, _ in CHILD.get(tn, []):
            ids = [x[0] for x in c.execute('SELECT id FROM %s WHERE %s=?' % (ch, fk2), (tid,)).fetchall()]
            for cid2 in ids:
                _purge_down(ch, cid2)
            c.execute('DELETE FROM %s WHERE %s=?' % (ch, fk2), (tid,))
    _purge_down(tbl, rid)
    att_purge(c, tbl, rid)
    c.execute('DELETE FROM %s WHERE id=?' % tbl, (rid,))
    log(c, user, '删除', '%s#%s' % (tbl, rid), '')
    if _po:
        try:
            po_sync(c, _po)
        except Exception as e:
            print('sync skip: %s' % e)
    c.commit()

def _opp_title(ld):
    nm = (ld.get('company') or '').strip() or '未命名客户'
    it = (ld.get('intent_item') or '').strip() or (ld.get('category') or '').strip()
    return (nm + ' · ' + it) if it else nm

def add_days(dstr, n):
    """基准日 + 天数 → 日期串；算不出返回 ''"""
    try:
        d = datetime.strptime(str(dstr)[:10], '%Y-%m-%d').date()
    except Exception:
        return ''
    try:
        return (d + timedelta(days=int(float(n)))).strftime('%Y-%m-%d')
    except Exception:
        return ''

# ============ 财务口径（应付 / 应收）·全系统唯一 ============
def _c2(x):
    """元 → 分（整数）。容忍 1,200 / ¥1,200.50 / 空格"""
    try:
        s = str(x if x is not None else '')
        for ch in (',', '，', ' ', '\u00a0', '\u00a5', '$', '\u20ac', '\uffe5', '元'):
            s = s.replace(ch, '')
        s = s.strip()
        if s == '':
            return 0
        return int(round(float(s) * 100))
    except Exception:
        return 0


def _f2(fen):
    return round((fen or 0) / 100.0, 2)


def _rate_of(x):
    try:
        s = str(x if x is not None else '').replace(',', '').replace('%', '').strip()
        if s == '':
            return 0.0
        return float(s)
    except Exception:
        return 0.0


def po_finance(c, rid):
    """采购单（应付）：货款 / 税率 / 税额 / 含税总额 / 已付 / 待付 / 付款状态
       全部按「分」整数计算，杜绝浮点误差。
       已付只认『已确认』的付款单 —— 财务核实过才算。"""
    r = c.execute('SELECT * FROM purchases WHERE id=?', (rid,)).fetchone()
    if not r:
        return None
    r = row2dict(r)
    price = _c2(r.get('price'))
    try:
        qty = float(str(r.get('qty') or 0).replace(',', ''))
    except Exception:
        qty = 0.0
    goods = int(round(price * qty))
    rate = _rate_of(r.get('tax_rate'))
    tax = int(round(goods * rate / 100.0))
    total = goods + tax
    paid = 0
    try:
        for x in c.execute("SELECT amount FROM payments_out WHERE po_id=? AND status='已确认'", (rid,)).fetchall():
            paid += _c2(x['amount'])
    except Exception:
        pass
    unpaid = total - paid
    if total <= 0 or paid <= 0:
        st = '未付款' if total > 0 else '—'
    elif paid >= total:
        st = '已付清'
    else:
        st = '部分付款'
    return {'goods': _f2(goods), 'tax_rate': round(rate, 2), 'tax': _f2(tax), 'total': _f2(total),
            'paid': _f2(paid), 'unpaid': _f2(unpaid), 'status': st}


def quote_sync(c, rid):
    """对内/对外报价唯一口径：
       成本 <- 明细行合计（有明细时）
       税额 = 成本 x 税率%（财务手填税额时以手填为准）
       内部成本价 = 成本 + 税额
       净利润 = 报价金额 - 内部成本价（同一币种口径）；净利率 = 净利润 / 报价金额
    """
    r = c.execute('SELECT * FROM quotes WHERE id=?', (rid,)).fetchone()
    if not r:
        return
    r = dict(r)
    def _f(x):
        try:
            return float(str(x).replace(',', '').strip() or 0)
        except Exception:
            return 0.0
    # 成本：有成本明细行时一律以明细合计为准；没有明细则回退业务手填的成本
    _cm = r.get('cost_manual')
    cost = _f(_cm) if (_cm not in (None, '')) else _f(r.get('cost'))
    try:
        _n, _nf, _s = c.execute(
            "SELECT COUNT(*),"
            " SUM(CASE WHEN TRIM(IFNULL(amount,''))<>'' THEN 1 ELSE 0 END),"
            " IFNULL(SUM(amount),0) FROM quote_items WHERE quote_id=?",
            (rid,)).fetchone()
        # 只有「金额已填」的行数 > 0 才用明细合计覆盖成本；只有空壳清单时保留手填成本
        if _nf and int(_nf) > 0:
            cost = round(float(_s or 0), 2)
    except Exception:
        pass
    rate = _f(r.get('tax_rate'))
    if str(r.get('tax_manual') or '') == '1' and r.get('tax_amt') not in (None, ''):
        tax = round(_f(r.get('tax_amt')), 2)
    else:
        tax = round(cost * rate / 100.0, 2)
    total = round(cost + tax, 2)
    amt = _f(r.get('amount'))
    net = round(amt - total, 2) if amt else None
    net_rate = round(net / amt * 100.0, 2) if (net is not None and amt) else None
    c.execute('UPDATE quotes SET cost=?, tax_amt=?, cost_total=?, net_amt=?, net_rate=? WHERE id=?',
              ('%.2f' % cost if cost else (r.get('cost') or ''), tax, total,
               ('' if net is None else net), ('' if net_rate is None else net_rate), rid))


def quote_items_recalc(c, qid):
    """明细行变动后：重算该报价单（成本/税额/净利润）"""
    try:
        quote_sync(c, int(qid))
    except Exception as e:
        print('qi recalc skip: %s' % e)


def po_sync(c, rid):
    """把财务口径写回采购单（税额/含税总额/已付/付款状态/应付到期日）"""
    f = po_finance(c, rid)
    if not f:
        return None
    c.execute('UPDATE purchases SET tax_amt=?, total_amt=?, paid_amt=?, pay_status=? WHERE id=?',
              ('%.2f' % f['tax'], '%.2f' % f['total'], '%.2f' % f['paid'], f['status'], rid))
    try:
        row = c.execute('SELECT odate, credit_days, pay_due FROM purchases WHERE id=?', (rid,)).fetchone()
        if row and not (row['pay_due'] or '').strip():
            v = add_days(row['odate'], row['credit_days'])
            if v:
                c.execute('UPDATE purchases SET pay_due=? WHERE id=?', (v, rid))
    except Exception:
        pass
    return f


def ct_finance(c, rid):
    """合同（应收）：合同额 / 税率 / 税额 / 含税总额"""
    r = c.execute('SELECT * FROM contracts WHERE id=?', (rid,)).fetchone()
    if not r:
        return None
    r = row2dict(r)
    amt = _c2(r.get('amount'))
    rate = _rate_of(r.get('tax_rate'))
    tax = int(round(amt * rate / 100.0))
    return {'amount': _f2(amt), 'tax_rate': round(rate, 2), 'tax': _f2(tax), 'total': _f2(amt + tax)}


def ct_sync(c, rid):
    f = ct_finance(c, rid)
    if not f:
        return None
    c.execute('UPDATE contracts SET tax_amt=?, total_amt=? WHERE id=?',
              ('%.2f' % f['tax'], '%.2f' % f['total'], rid))
    return f


def proj_receive(c, pid):
    """项目应收：含税合同总额 / 已回款 / 待收 / 综合税率"""
    tot = 0
    tax = 0
    for x in c.execute("SELECT id, amount, tax_rate, total_amt FROM contracts WHERE proj_id=? AND status!='已终止'", (pid,)).fetchall():
        f = ct_finance(c, x['id'])
        if f:
            tot += _c2(f['total'])
            tax += _c2(f['tax'])
    paid = 0
    for x in c.execute("SELECT amount FROM payments WHERE proj_id=? AND status IN ('部分回款','已结清')", (pid,)).fetchall():
        paid += _c2(x['amount'])
    rate = (round(tax * 100.0 / tot, 2) if tot else 0.0)
    return {'total': _f2(tot), 'paid': _f2(paid), 'unpaid': _f2(tot - paid), 'tax_rate': rate}


def pay_status_for(c, pid, add_amt=0.0, exclude_id=None):
    """回款单审核后该置什么状态：按项目应收累计判断 已结清 / 部分回款"""
    try:
        r = proj_receive(c, pid)
    except Exception:
        r = {'total': 0, 'paid': 0}
    tot = _c2(r.get('total'))
    paid = _c2(r.get('paid'))
    if exclude_id:
        x = c.execute('SELECT amount, status FROM payments WHERE id=?', (exclude_id,)).fetchone()
        if x and (x['status'] or '') in ('部分回款', '已结清'):
            paid -= _c2(x['amount'])
    paid += _c2(add_amt)
    if tot > 0 and paid >= tot - 0.01:
        return '已结清'
    return '部分回款' if paid > 0 else '待确认'


def fill_pay_due(c, tbl, rid):
    """合同：签约日 + 账期 → 付款截止日；回款：回款日 + 账期 → 应收到期日。只在空的时候补"""
    try:
        if tbl == 'contracts':
            r = c.execute('SELECT sign_date, credit_days, pay_due FROM contracts WHERE id=?', (rid,)).fetchone()
            if not r:
                return
            if not (r['pay_due'] or '').strip():
                v = add_days(r['sign_date'], r['credit_days'])
                if v:
                    c.execute('UPDATE contracts SET pay_due=? WHERE id=?', (v, rid))
                    c.commit()
        elif tbl == 'quotes':
            r = c.execute('SELECT qdate, credit_days, pay_due FROM quotes WHERE id=?', (rid,)).fetchone()
            if not r:
                return
            if not (r['pay_due'] or '').strip():
                v = add_days(r['qdate'], r['credit_days'])
                if v:
                    c.execute('UPDATE quotes SET pay_due=? WHERE id=?', (v, rid))
                    c.commit()
        elif tbl == 'purchases':
            r = c.execute('SELECT odate, credit_days, pay_due FROM purchases WHERE id=?', (rid,)).fetchone()
            if not r:
                return
            if not (r['pay_due'] or '').strip():
                v = add_days(r['odate'], r['credit_days'])
                if v:
                    c.execute('UPDATE purchases SET pay_due=? WHERE id=?', (v, rid))
                    c.commit()
        elif tbl == 'payments':
            r = c.execute('SELECT pdate, credit_days, due_date FROM payments WHERE id=?', (rid,)).fetchone()
            if not r:
                return
            if not (r['due_date'] or '').strip():
                v = add_days(r['pdate'], r['credit_days'])
                if v:
                    c.execute('UPDATE payments SET due_date=? WHERE id=?', (v, rid))
                    c.commit()
    except Exception as e:
        print('fill_pay_due skip: %s' % e)

def sync_a_opp(c, lid, user=None):
    """A 类线索自动进机会池。
       A 类：还没有机会点 → 自动建一个（auto_lead=1），线索状态置『转机会点』
       掉到 B/C：只有自己自动建的、且还没评审/报价等下游 → 收回；已有的手工单不动"""
    try:
        r = c.execute('SELECT * FROM leads WHERE id=?', (lid,)).fetchone()
        if not r:
            return None
        ld = row2dict(r)
        gp = c.execute('SELECT * FROM opportunities WHERE lead_id=?', (lid,)).fetchall()
        gp = [row2dict(x) for x in gp]
        auto = [x for x in gp if str(x.get('auto_lead') or '') == '1']
        isA = (ld.get('grade') or '').strip().startswith('A')
        if isA:
            if gp:
                # 线索重新评回 A：之前退回的机会点恢复回机会池
                _back = [x for x in gp if str(x.get('ret') or '') == '1']
                if _back:
                    for _x in _back:
                        c.execute('UPDATE opportunities SET ret=?,ret_at=?,ret_by=?,grade=?,updated=? WHERE id=?',
                                  ('', '', '', (ld.get('grade') or '').strip(), nowstr(), _x['id']))
                    if (ld.get('status') or '') != '转机会点':
                        c.execute('UPDATE leads SET status=?,updated=? WHERE id=?', ('转机会点', nowstr(), lid))
                    log(c, user or '系统', '恢复入池', 'leads#%s' % lid,
                        '线索重新评 A → %d 个机会点恢复回机会池' % len(_back))
                    c.commit()
                if auto:  # 只补空值：机会点上她填过的内容绝不覆盖
                    a0 = auto[0]
                    ttl = _opp_title(ld)
                    _ldg = (ld.get('grade') or '').strip()
                    _sets, _vals = [], []
                    if not (a0.get('title') or '').strip() and ttl:
                        _sets.append('title=?'); _vals.append(ttl)
                    if not (a0.get('country') or '').strip() and (ld.get('country') or ''):
                        _sets.append('country=?'); _vals.append(ld.get('country'))
                    if not (a0.get('city') or '').strip() and (ld.get('city') or ''):
                        _sets.append('city=?'); _vals.append(ld.get('city'))
                    if _ldg and (a0.get('grade') or '') != _ldg:
                        _sets.append('grade=?'); _vals.append(_ldg)
                    if _sets:
                        _sets.append('updated=?'); _vals.append(nowstr())
                        _vals.append(a0['id'])
                        c.execute('UPDATE opportunities SET %s WHERE id=?' % ','.join(_sets), _vals)
                        c.commit()
                return None
            data = {
                'lead_id': lid,
                'title': _opp_title(ld),
                'country': ld.get('country') or '',
                'city': ld.get('city') or '',
                'ptype': '技术服务' if (ld.get('intent_type') or '') == '服务' else '成套项目',
                'amount': 0,
                'currency': 'USD',
                'prob': 60,
                'grade': (ld.get('grade') or '').strip(),
                'owner': ld.get('owner') or (user or ''),
                'note': 'A 类线索自动进入机会池',
                'auto_lead': '1',
            }
            oid = create(c, 'opportunities', data, user or '系统')
            if (ld.get('status') or '') != '转机会点':
                c.execute('UPDATE leads SET status=?,updated=? WHERE id=?', ('转机会点', nowstr(), lid))
                c.commit()
            log(c, user or '系统', '自动入池', 'leads#%s' % lid, 'A 类线索 → 机会点 %.40s' % _opp_title(ld))
            c.commit()
            return oid
        else:
            if not auto:
                return None
            a0 = auto[0]
            kids = 0
            for child, fk, _ in CHILD.get('opportunities', []):
                try:
                    kids += c.execute('SELECT COUNT(*) n FROM %s WHERE %s=?' % (child, fk), (a0['id'],)).fetchone()['n']
                except Exception:
                    pass
            if kids:
                return None
            # 铁律：只动流程字段（ret 标记），绝不 DELETE —— 业务信息原封不动
            c.execute('UPDATE opportunities SET ret=?,ret_at=?,ret_by=?,updated=? WHERE id=?',
                      ('1', nowstr(), user or '系统', nowstr(), a0['id']))
            if (ld.get('status') or '') == '转机会点':
                c.execute('UPDATE leads SET status=?,updated=? WHERE id=?', ('持续跟进', nowstr(), lid))
            log(c, user or '系统', '自动出池', 'leads#%s' % lid,
                '线索降级（%s）→ 自动机会点退回线索池（保留数据，标记 ret=1）' % (ld.get('grade') or ''))
            c.commit()
            return None
    except Exception:
        import traceback
        traceback.print_exc()
        return None

def return_to_leads_on_grade(c, oid, user=None):
    """机会池里把客户等级改成 B/C → 这个机会点退回线索池。
       - 机会点打 ret=1（不删，评审/报价等资料全留着）
       - 对应线索的等级同步改成 B/C，状态从『转机会点』回到『持续跟进』
       - 线索重新出现在线索池；以后线索再评回 A，机会点自动恢复回池"""
    try:
        r = c.execute('SELECT * FROM opportunities WHERE id=?', (oid,)).fetchone()
        if not r:
            return None
        o = row2dict(r)
        g = (o.get('grade') or '').strip()
        if not g:
            return None          # 没评，不动
        if g.startswith('A'):
            # 从 B/C 又评回 A → 有退回标记就恢复回池
            if str(o.get('ret') or '') == '1':
                c.execute('UPDATE opportunities SET ret=?,ret_at=?,ret_by=?,updated=? WHERE id=?',
                          ('', '', '', nowstr(), oid))
                lid0 = o.get('lead_id')
                if lid0:
                    c.execute('UPDATE leads SET grade=?,status=?,updated=? WHERE id=?',
                              (g, '转机会点', nowstr(), lid0))
                log(c, user or '系统', '恢复入池', 'opportunities#%s' % oid,
                    '客户等级重新评 A → 机会点恢复回机会池')
                c.commit()
                return 'back'
            return None
        if str(o.get('ret') or '') == '1':
            return None          # 已经退回过了
        lid = o.get('lead_id')
        if not lid:
            c.execute('UPDATE opportunities SET ret=?,ret_at=?,ret_by=?,updated=? WHERE id=?',
                      ('1', nowstr(), user or '', nowstr(), oid))
            log(c, user or '系统', '移出机会池', 'opportunities#%s' % oid,
                '客户等级 %s，没有关联线索 → 只移出机会池' % g)
            c.commit()
            return 'nolead'
        lr = c.execute('SELECT * FROM leads WHERE id=?', (lid,)).fetchone()
        if not lr:
            return None
        ld = row2dict(lr)
        _st = '持续跟进' if (ld.get('status') or '') == '转机会点' else (ld.get('status') or '持续跟进')
        c.execute('UPDATE leads SET grade=?,status=?,updated=? WHERE id=?',
                  (g, _st, nowstr(), lid))
        c.execute('UPDATE opportunities SET ret=?,ret_at=?,ret_by=?,updated=? WHERE id=?',
                  ('1', nowstr(), user or '', nowstr(), oid))
        log(c, user or '系统', '退回线索池', 'opportunities#%s' % oid,
            '客户等级评 %s → 退回线索池（线索 %.40s）' % (g, ld.get('company') or ''))
        c.commit()
        return 'ok'
    except Exception:
        import traceback
        traceback.print_exc()
        return None


FILES = os.path.join(BASE, 'files')
ATT_MAX = 200 * 1024 * 1024

def att_list(c, tbl, rid):
    try:
        rs = c.execute('SELECT * FROM attachments WHERE tbl=? AND rid=? ORDER BY id DESC',
                       (tbl, int(rid))).fetchall()
        return [row2dict(x) for x in rs]
    except Exception:
        return []

def att_dir(tbl, rid):
    d = os.path.join(FILES, '%s_%d' % (tbl, int(rid)))
    if not os.path.isdir(d):
        os.makedirs(d)
    return d

def att_abs(p):
    """把库里存的附件路径解析成当前机器上的真实路径（兼容旧版绝对路径 / 跨系统迁移）"""
    p = (p or '').strip()
    if not p:
        return ''
    p2 = p.replace('\\', '/')
    if os.path.isabs(p2) and os.path.exists(p2):
        return p2
    q = os.path.join(BASE, *[x for x in p2.split('/') if x])
    if os.path.exists(q):
        return q
    bn = os.path.basename(p2)
    if bn:
        for root, _dns, fns in os.walk(FILES):
            if bn in fns:
                return os.path.join(root, bn)
    return ''

def att_save(c, tbl, rid, name, raw, mime, user):
    d = att_dir(tbl, rid)
    cur = c.execute('INSERT INTO attachments(tbl,rid,name,size,mime,path,user,created) VALUES(?,?,?,?,?,?,?,?)',
                    (tbl, int(rid), name, len(raw), mime or '', '', user, nowstr()))
    aid = cur.lastrowid
    safe = re.sub(r'[\\/:*?"<>|\r\n]+', '_', name)[-120:] or 'file'
    fp = os.path.join(d, '%d__%s' % (aid, safe))
    # 统一存「相对路径 + 正斜杠」：换机器 / Windows↔Linux 迁移都不会失效
    rel = 'files/%s_%d/%d__%s' % (tbl, int(rid), aid, safe)
    c.execute('UPDATE attachments SET path=? WHERE id=?', (rel, aid))
    with open(fp, 'wb') as f:
        f.write(raw)
    return aid, fp

def att_purge(c, tbl, rid):
    try:
        rs = c.execute('SELECT * FROM attachments WHERE tbl=? AND rid=?', (tbl, int(rid))).fetchall()
    except Exception:
        return
    for r in rs:
        r = row2dict(r)
        try:
            if r.get('path') and os.path.exists(r['path']):
                os.remove(r['path'])
        except Exception:
            pass
    try:
        c.execute('DELETE FROM attachments WHERE tbl=? AND rid=?', (tbl, int(rid)))
    except Exception:
        pass

def detail(c, tbl, rid, user=None):
    r = c.execute('SELECT * FROM %s WHERE id=?' % tbl, (rid,)).fetchone()
    if not r: return None
    if tbl == 'customers' and user and not can_see_customer(c, rid, user):
        return None
    if tbl == 'contracts' and user and not can_see_contract(c, rid, user):
        return None
    if tbl == 'purchases' and user and user not in PUR_SEE:
        return None
    if tbl == 'quotes' and user and user not in QUOTE_IN_ALLOW and (row2dict(r).get('qscope') or '') == '对内':
        return None
    d = row2dict(r)
    kids = {}
    for child, fk, label in CHILD.get(tbl, []):
        if child == 'purchases' and user and user not in PUR_SEE:
            kids[child] = []
            continue
        rs = c.execute('SELECT * FROM %s WHERE %s=? ORDER BY id DESC' % (child, fk), (rid,)).fetchall()
        kids[child] = [row2dict(x) for x in rs]
        if child == 'projects':
            for x in kids[child]:
                fin = project_finance(c, x['id'])
                x.update({'stage': project_stage(c, x['id']), 'amount_usd': fin['contract_usd'],
                          'paid_usd': fin['paid_usd'], 'due_usd': fin['due_usd'], 'rate': fin['rate']})
    d['_children'] = kids
    d['_attach'] = att_list(c, tbl, rid)
    if tbl == 'projects':
        fin = project_finance(c, rid)
        d.update({'stage': project_stage(c, rid), 'amount_usd': fin['contract_usd'],
                  'paid_usd': fin['paid_usd'], 'due_usd': fin['due_usd'], 'rate': fin['rate']})
    if tbl == 'purchases':
        try:
            _f0 = po_finance(c, rid)
            if _f0:
                d['_total'] = _f0['total']; d['_tax'] = _f0['tax']; d['_tax_rate'] = _f0['tax_rate']
                d['_paid'] = _f0['paid']; d['_unpaid'] = _f0['unpaid']; d['_pay_st'] = _f0['status']
        except Exception:
            pass
    if tbl == 'contracts':
        try:
            _f1 = ct_finance(c, rid)
            if _f1:
                d['_total'] = _f1['total']; d['_tax'] = _f1['tax']; d['_tax_rate'] = _f1['tax_rate']
        except Exception:
            pass
    if tbl == 'inbounds':
        try:
            _po2 = c.execute('SELECT po_no, supplier FROM purchases WHERE id=?', (d.get('po_id') or 0,)).fetchone()
            d['po_no'] = (_po2['po_no'] if _po2 else '') or ''
            if not (d.get('supplier') or '') and _po2:
                d['supplier'] = _po2['supplier'] or ''
        except Exception:
            pass
        try:
            _pj = c.execute('SELECT proj_no, title FROM projects WHERE id=?', (d.get('proj_id') or 0,)).fetchone()
            d['proj_no'] = (_pj['proj_no'] if _pj else '') or ''
            d['proj_name'] = ((_pj['title'] or '') if _pj else '')
        except Exception:
            pass
    return d

# ============ 看板统计 ============
def summary(c):
    leads = c.execute('SELECT * FROM leads').fetchall()
    opps = c.execute('SELECT * FROM opportunities').fetchall()
    projs = c.execute('SELECT * FROM projects').fetchall()
    contracts = c.execute('SELECT * FROM contracts WHERE status!="已终止"').fetchall()
    payments = c.execute('SELECT * FROM payments WHERE status!="待确认"').fetchall()

    contract_usd = sum(usd(r['amount'], r['currency']) for r in contracts)
    paid_usd = sum(usd(r['amount'], r['currency']) for r in payments)
    due_usd = round(contract_usd - paid_usd, 2)

    # 项目维度结清
    settled = 0
    proj_list = []
    for p in projs:
        fin = project_finance(c, p['id'])
        st = project_stage(c, p['id'])
        proj_list.append({'id': p['id'], 'proj_no': p['proj_no'], 'title': p['title'],
                          'country': p['country'], 'city': p['city'], 'owner': p['owner'],
                          'stage': st, 'contract_usd': fin['contract_usd'], 'paid_usd': fin['paid_usd'],
                          'due_usd': fin['due_usd'], 'rate': fin['rate']})
        if st == '完成': settled += 1

    # 线索
    a_cnt = sum(1 for r in leads if (r['grade'] or '').startswith('A'))
    lead_by_src = {}
    for r in leads:
        lead_by_src[r['source'] or '未填'] = lead_by_src.get(r['source'] or '未填', 0) + 1

    # 国家分布
    by_country = {}
    for p in projs:
        k = p['country'] or '未填'
        by_country[k] = by_country.get(k, 0) + 1

    # 阶段分布
    stage_dist = {s: 0 for s in STAGES}
    for x in proj_list:
        stage_dist[x['stage']] = stage_dist.get(x['stage'], 0) + 1

    # 待跟进
    td = today()
    soon = (date.today() + timedelta(days=7)).isoformat()
    follow = []
    for r in leads:
        nf = r['next_follow'] or ''
        if nf and nf <= soon:
            follow.append({'lead_no': r['lead_no'], 'company': r['company'], 'country': r['country'],
                           'grade': r['grade'], 'next_follow': nf, 'owner': r['owner'],
                           'overdue': nf < td})

    # 评审待办
    pending_reviews = []
    for o in opps:
        done = c.execute('SELECT COUNT(*) n FROM reviews WHERE opp_id=?', (o['id'],)).fetchone()['n']
        if done < 4:
            pending_reviews.append({'opp_no': o['opp_no'], 'title': o['title'],
                                    'amount': o['amount'], 'currency': o['currency'],
                                    'step': REVIEW_STEPS[done] if done < 4 else '完成',
                                    'done': done})

    # 库存预警
    low = c.execute('SELECT * FROM products WHERE CAST(stock AS REAL) <= CAST(stock_min AS REAL)').fetchall()

    # 逾期应收（合同已签、未结清、签约超 60 天）
    overdue = []
    cut = (date.today() - timedelta(days=60)).isoformat()
    for ct in contracts:
        sd = ct['sign_date'] or ''
        if sd and sd <= cut:
            fin = project_finance(c, ct['proj_id'])
            if fin['due_usd'] > 0.01:
                overdue.append({'contract_no': ct['contract_no'], 'name': ct['name'],
                                'due_usd': fin['due_usd'], 'sign_date': sd})

    logs = c.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 30').fetchall()

    return {
        'leads_total': len(leads),
        'leads_a': a_cnt,
        'opps_total': len(opps),
        'opps_amount_usd': round(sum(usd(o['amount'], o['currency']) for o in opps), 2),
        'projects_total': len(projs),
        'contract_total_usd': round(contract_usd, 2),
        'paid_total_usd': round(paid_usd, 2),
        'due_total_usd': due_usd,
        'settled': settled,
        'signed_count': len(contracts),
        'proj_list': proj_list,
        'stage_dist': stage_dist,
        'lead_by_src': lead_by_src,
        'by_country': by_country,
        'follow': follow,
        'pending_reviews': pending_reviews,
        'low_stock': [row2dict(r) for r in low],
        'overdue_ar': overdue,
        'logs': [row2dict(r) for r in logs],
        'today': td,
    }

# ============ 演示数据 ============
def seed(c):
    clear(c)
    U = '张伟'
    # 客户
    cust = [
        ('UZ-TAS-001','TOSHKENT ELEKTRO QURILMA','Toshkent Elektro Qurilma MChJ','乌兹别克斯坦','塔什干','终端用户','中国制造网','A 高意向','陈可雨'),
        ('UZ-SAM-002','SAMARKAND ENERGY LLC','Samarqand Energetika MChJ','乌兹别克斯坦','撒马尔罕','工程商','新媒体推广','A 高意向','王嘉译'),
        ('KZ-ALM-003','ALMATY POWER SYSTEMS','Almaty Power Systems LLP','哈萨克斯坦','阿拉木图','工程商','展会','B 一般意向','张茹滟'),
        ('KG-BSK-004','BISHKEK ELECTRO SERVIS','Bishkek Elektro Servis','吉尔吉斯斯坦','比什凯克','经销商','老客户转介绍','C 弱意向','陈可雨'),
        ('TM-ASH-005','ASHGABAT INDUSTRIAL GROUP','Ashgabat Industrial Group','土库曼斯坦','阿什哈巴德','终端用户','市场开发','A 高意向','王嘉译'),
    ]
    cids = {}
    for code, ne, nl, co, ci, ct, src, gr, ow in cust:
        d = {'code': code, 'name_en': ne, 'name_local': nl, 'country': co, 'city': ci,
             'ctype': ct, 'source': src, 'grade': gr, 'owner': ow, 'first_contact': '2026-11-20'}
        cids[code] = create(c, 'customers', d, U)

    # 线索
    leads = [
        ('中国制造网','TOSHKENT ELEKTRO QURILMA','乌兹别克斯坦','塔什干','Aziz Karimov','采购总监','+998 90 123 4567','a.karimov@teq.uz','10kV 变电站改造，需成套设备','高压成套柜','$680,000','A 高意向','转机会点','陈可雨','2026-11-25','2026-11-28'),
        ('新媒体推广','SAMARKAND ENERGY LLC','乌兹别克斯坦','撒马尔罕','Dilshod Nigmatov','项目经理','+998 91 234 5678','d.nigmatov@samenergy.uz','工厂配电升级，低压柜 20 面','低压成套柜','$280,000','A 高意向','持续跟进','王嘉译','2026-11-24','2026-11-25'),
        ('展会','ALMATY POWER SYSTEMS','哈萨克斯坦','阿拉木图','Yerlan Abdullaev','技术总监','+7 701 234 5678','e.abdullaev@almatypower.kz','商业综合体配电，含中压柜与变压器','成套项目','$1,200,000','B 一般意向','初次联系','张茹滟','2026-11-22','2026-11-27'),
        ('老客户转介绍','BISHKEK ELECTRO SERVIS','吉尔吉斯斯坦','比什凯克','Aibek Asanov','总经理','+996 555 123 456','a.asanov@bes.kg','零散元器件采购，量小','电气元器件','$15,000','C 弱意向','暂时搁置','陈可雨','2026-11-10',''),
        ('市场开发','ASHGABAT INDUSTRIAL GROUP','土库曼斯坦','阿什哈巴德','Merdan Rejepov','设备部经理','+993 65 123 456','m.rejepov@aig.tm','新建工厂低压配电，30 面柜','低压成套柜','$850,000','A 高意向','持续跟进','王嘉译','2026-11-23','2026-11-25'),
        ('邮件开发','DUSHANBE ELECTRIC CO.','塔吉克斯坦','杜尚别','Rustam Hojiyev','采购','+992 93 123 4567','r.hojiyev@dec.tj','询价后无回复','电气元器件','$8,000','C 弱意向','无效关闭','张茹滟','2026-11-05',''),
    ]
    lids = []
    for src, co, cn, ci, ct, ti, ph, em, dm, cat, bg, gr, st, ow, lf, nf in leads:
        d = {'source': src, 'company': co, 'country': cn, 'city': ci, 'contact': ct, 'title': ti,
             'phone': ph, 'email': em, 'demand': dm, 'category': cat, 'budget': bg, 'grade': gr,
             'status': st, 'owner': ow, 'last_follow': lf, 'next_follow': nf}
        if st == '无效关闭': d['close_reason'] = '无采购计划'
        lids.append(create(c, 'leads', d, U))

    # 机会点
    opps = [
        (lids[0], cids['UZ-TAS-001'], '塔什干变电站配电改造项目', '乌兹别克斯坦','塔什干','成套项目', 680000, 'USD','陈可雨'),
        (lids[1], cids['UZ-SAM-002'], '撒马尔罕工厂配电升级', '乌兹别克斯坦','撒马尔罕','成套项目', 280000, 'USD','王嘉译'),
        (lids[2], cids['KZ-ALM-003'], '阿拉木图商业综合体配电项目', '哈萨克斯坦','阿拉木图','成套项目', 1200000, 'USD','张茹滟'),
        (lids[4], cids['TM-ASH-005'], '阿什哈巴德工厂低压配电项目', '土库曼斯坦','阿什哈巴德','成套项目', 850000, 'USD','王嘉译'),
    ]
    oids = []
    for lid, cid, ti, co, ci, pt, am, cur, ow in opps:
        oids.append(create(c, 'opportunities', {'lead_id': lid, 'customer_id': cid, 'title': ti,
            'country': co, 'city': ci, 'ptype': pt, 'amount': am, 'currency': cur,
            'prob': 60, 'owner': ow}, U))

    # 评审：JD-001 走完 3 步，JD-002 走完 2 步，JD-003 走完 1 步，JD-004 全走完
    for i, steps in [(0, 3), (1, 2), (2, 1), (3, 4)]:
        for s in range(steps):
            create(c, 'reviews', {'opp_id': oids[i], 'step': REVIEW_STEPS[s],
                                  'reviewer': ['熊丽君','熊丽君','熊丽君','张伟'][s],
                                  'result': '通过', 'comment': '资料齐全，同意推进',
                                  'rdate': '2026-11-24'}, U)

    # 项目
    projs = [
        (cids['TM-ASH-005'], '阿什哈巴德工厂低压配电项目','土库曼斯坦','阿什哈巴德', 850000,'USD','熊丽君','2026-11-20'),
        (cids['UZ-TAS-001'], '塔什干变电站配电改造项目','乌兹别克斯坦','塔什干', 680000,'USD','熊丽君','2026-11-21'),
        (cids['UZ-SAM-002'], '撒马尔罕工厂配电升级','乌兹别克斯坦','撒马尔罕', 280000,'USD','陈可雨','2026-11-24'),
    ]
    pids = []
    for cid, ti, co, ci, am, cur, ow, sd in projs:
        pids.append(create(c, 'projects', {'customer_id': cid, 'title': ti, 'country': co, 'city': ci,
            'amount': am, 'currency': cur, 'owner': ow, 'sign_date': sd}, U))

    # 报价
    create(c, 'quotes', {'proj_id': pids[0], 'customer_id': cids['TM-ASH-005'], 'amount': 850000,
        'currency':'USD','qdate':'2026-11-18','valid_days':30,'incoterm':'FOB','pay_term':'T/T 30%定金+70%见提单','status':'客户接受'}, U)
    create(c, 'quotes', {'proj_id': pids[1], 'customer_id': cids['UZ-TAS-001'], 'amount': 680000,
        'currency':'USD','qdate':'2026-11-19','valid_days':30,'incoterm':'CIF','pay_term':'T/T 30%定金+70%见提单','status':'客户接受'}, U)
    create(c, 'quotes', {'proj_id': pids[2], 'customer_id': cids['UZ-SAM-002'], 'amount': 280000,
        'currency':'USD','qdate':'2026-11-24','valid_days':30,'incoterm':'FOB','pay_term':'T/T 30%定金+70%见提单','status':'已发出'}, U)

    # 合同
    create(c, 'contracts', {'proj_id': pids[0], 'customer_id': cids['TM-ASH-005'],
        'name':'阿什哈巴德低压配电柜采购合同','amount':850000,'currency':'USD','sign_date':'2026-11-20',
        'incoterm':'FOB','pay_term':'T/T 30%定金+70%见提单','status':'执行中'}, U)
    create(c, 'contracts', {'proj_id': pids[1], 'customer_id': cids['UZ-TAS-001'],
        'name':'塔什干变电站配电改造合同','amount':680000,'currency':'USD','sign_date':'2026-11-21',
        'incoterm':'CIF','pay_term':'T/T 30%定金+70%见提单','status':'执行中'}, U)

    # 生产
    create(c, 'production', {'proj_id': pids[0], 'product':'低压成套配电柜','spec':'GGD 380V 3200A',
        'qty':30,'unit':'面','progress':45,'plan_start':'2026-11-22','plan_end':'2026-12-20','status':'生产中'}, U)
    create(c, 'production', {'proj_id': pids[1], 'product':'高压成套柜','spec':'KYN28-12 1250A',
        'qty':10,'unit':'面','progress':100,'plan_start':'2026-11-22','plan_end':'2026-12-10','status':'已入库'}, U)

    # 采购
    create(c, 'purchases', {'proj_id': pids[0], 'material':'真空断路器','spec':'VS1-12/1250-31.5',
        'qty':20,'unit':'台','supplier':'正泰电器','price':8600,'currency':'CNY','odate':'2026-11-23','status':'在途'}, U)
    create(c, 'purchases', {'proj_id': pids[1], 'material':'真空断路器','spec':'VS1-12/1250-31.5',
        'qty':10,'unit':'台','supplier':'正泰电器','price':8600,'currency':'CNY','odate':'2026-11-23','status':'已入库'}, U)

    # 出库
    create(c, 'outbounds', {'proj_id': pids[1], 'detail':'高压成套柜 10 面，箱号 1-12','boxes':12,
        'odate':'2026-11-24','status':'已装箱'}, U)

    # 发货
    create(c, 'shipments', {'proj_id': pids[1], 'dest':'乌兹别克斯坦 塔什干','transport':'铁路',
        'bl_no':'BL-2026-00123','etd':'2026-11-26','eta':'2026-12-08','status':'已报关'}, U)

    # 回款
    create(c, 'payments', {'proj_id': pids[1], 'customer_id': cids['UZ-TAS-001'], 'amount':204000,
        'currency':'USD','pdate':'2026-11-25','method':'T/T 电汇','status':'部分回款'}, U)

    # 产品
    prods = [
        ('P-001','高压成套柜 KYN28','成套设备','KYN28-12 1250A','面', 68000,'USD', 3, 5),
        ('P-002','低压成套柜 GGD','成套设备','GGD 380V 3200A','面', 12500,'USD', 8, 10),
        ('P-003','MNS 抽屉柜','成套设备','MNS 4000A','面', 26000,'USD', 2, 3),
        ('P-004','干式变压器 SCB13','成套设备','SCB13-1000kVA','台', 42000,'USD', 1, 2),
        ('P-005','箱式变电站','成套设备','YB-12/0.4-630','台', 78000,'USD', 0, 2),
        ('P-006','真空断路器 VS1','元器件','VS1-12/1250-31.5','台', 1200,'USD', 40, 20),
        ('P-007','智能监测装置 DXN8-Q','元器件','DXN8-Q','只', 320,'USD', 15, 30),
        ('P-008','无功补偿装置 SVG','元器件','SVG-100kvar','套', 18000,'USD', 4, 3),
    ]
    for code, nm, cat, sp, un, pr, cur, st, mn in prods:
        create(c, 'products', {'code':code,'name':nm,'category':cat,'spec':sp,'unit':un,
            'price':pr,'currency':cur,'stock':st,'stock_min':mn}, U)

    # 供应商
    sups = [
        ('GYS-001','正泰电器','断路器/开关','施经理','138-0013-8000','sales@chint.example','浙江乐清'),
        ('GYS-002','德力西电气','低压电器','王经理','138-0013-8001','sales@delixi.example','浙江乐清'),
        ('GYS-003','宝钢股份','钢板/柜体','李经理','138-0013-8002','sales@baosteel.example','上海'),
        ('GYS-004','许继电气','继保装置','赵经理','138-0013-8003','sales@xj.example','河南许昌'),
    ]
    for code, nm, cat, ct, ph, em, ad in sups:
        create(c, 'suppliers', {'code':code,'name':nm,'category':cat,'contact':ct,'phone':ph,'email':em,'addr':ad}, U)

    log(c, U, '系统', '演示数据', '5 客户 / 6 线索 / 4 机会点 / 3 项目 / 全流程单据')
    c.commit()

def clear(c):
    for t in list(TABLES.keys()):
        c.execute('DELETE FROM %s' % t)
    c.execute('DELETE FROM logs')
    c.commit()


# ============ HTTP 服务 ============
class H(BaseHTTPRequestHandler):
    server_version = 'XiuYuanLTC/2.1'
    def log_message(self, *a):
        pass

    def _api_login(self):
        import secrets as _secrets
        d = self._body() or {}
        uname = (d.get('uname') or '').strip()
        pwd = d.get('pwd') or ''
        if not uname:
            return self._json({'error': '请选择登录人'}, 400)
        ur = user_row(uname)
        if not ur:
            return self._json({'error': '没有这个人'}, 400)
        hp = (ur.get('pwd_hash') or '').strip()
        if hp:
            if _h(pwd, ur.get('pwd_salt') or '') != hp:
                return self._json({'error': '密码不对'}, 400)
        tk = _secrets.token_hex(24)
        SESS[tk] = {'uname': uname, 'as': uname, 'ro': 0, 'exp': _now_ts() + 7 * 24 * 3600}
        c = conn()
        try:
            c.execute('UPDATE users SET last_login=? WHERE uname=?', (nowstr(), uname))
            c.commit()
            log(c, uname, '登录', '用户', '登录系统')
            c.commit()
        finally:
            c.close()
        try:
            c2 = conn()
            try:
                _r2 = c2.execute('SELECT IFNULL(must_set,0) AS ms FROM users WHERE uname=?', (uname,)).fetchone()
                _ms = int(_r2['ms'] or 0) if _r2 else 0
            finally:
                c2.close()
        except Exception:
            _ms = 0
        return self._json({'ok': True, 'token': tk, 'user': uname,
                           'must_set': _ms, 'ro': 0})

    def _api_set_pwd(self):
        s = self._sess()
        if not s:
            return self._json({'error': '请先登录'}, 401)
        if s.get('ro'):
            return self._json({'error': '查看模式下不能改密码'}, 403)
        d = self._body() or {}
        old = d.get('old') or ''
        new = (d.get('new') or '').strip()
        if len(new) < 4:
            return self._json({'error': '新密码至少 4 位'}, 400)
        uname = s.get('uname')
        ur = user_row(uname)
        if not ur:
            return self._json({'error': '用户不存在'}, 400)
        hp = (ur.get('pwd_hash') or '').strip()
        _must = int(ur.get('must_set') or 0) == 1
        if hp and not _must and _h(old, ur.get('pwd_salt') or '') != hp:
            return self._json({'error': '旧密码不对'}, 400)
        import secrets as _secrets
        salt = _secrets.token_hex(8)
        c = conn()
        try:
            c.execute('UPDATE users SET pwd_hash=?, pwd_salt=?, must_set=0, updated=? WHERE uname=?',
                      (_h(new, salt), salt, nowstr(), uname))
            log(c, uname, '改密码', '用户', '自己修改了登录密码')
            c.commit()
        finally:
            c.close()
        return self._json({'ok': True})

    def _api_pwd_reset(self):
        s = self._sess()
        cu = self._sess_user()
        if cu != '张伟':
            return self._json({'error': '只有张伟能重置密码'}, 403)
        if s and s.get('ro'):
            return self._json({'error': '查看模式下不能重置'}, 403)
        d = self._body() or {}
        uname = (d.get('uname') or '').strip()
        if not uname:
            return self._json({'error': '请指定人'}, 400)
        tmp = (d.get('tmp') or '').strip()
        if len(tmp) < 4:
            return self._json({'error': '请先给一个临时密码（至少 4 位），让本人先用它登录'}, 400)
        import secrets as _sec
        salt = _sec.token_hex(8)
        c = conn()
        try:
            c.execute('UPDATE users SET pwd_hash=?, pwd_salt=?, must_set=1, updated=? WHERE uname=?',
                      (_h(tmp, salt), salt, nowstr(), uname))
            log(c, '张伟', '重置密码', uname, '设为临时密码，本人登录后必须重设新密码')
            c.commit()
        finally:
            c.close()
        return self._json({'ok': True})

    def _api_switch(self):
        import secrets as _secrets
        s = self._sess()
        _cu = (s.get('uname') if s else '') or self._raw_user()
        if _cu != '张伟':
            return self._json({'error': '只有张伟可以查看其他人的界面'}, 403)
        d = self._body() or {}
        target = (d.get('uname') or '').strip()
        if not target:
            return self._json({'error': '请指定人'}, 400)
        if s and s.get('ro') and target != '张伟':
            return self._json({'error': '查看模式下只能切回张伟本人'}, 403)
        if not user_row(target):
            return self._json({'error': '没有这个人'}, 400)
        if target == '张伟':
            SESS.pop((self.headers.get('X-Token') or '').strip(), None)
            tk = _secrets.token_hex(24)
            SESS[tk] = {'uname': '张伟', 'as': '张伟', 'ro': 0, 'exp': _now_ts() + 7 * 24 * 3600}
            return self._json({'ok': True, 'token': tk, 'user': '张伟', 'ro': 0, 'actor': ''})
        tk = _secrets.token_hex(24)
        SESS[tk] = {'uname': '张伟', 'as': target, 'ro': 1, 'exp': _now_ts() + 7 * 24 * 3600}
        c = conn()
        try:
            log(c, '张伟', '查看身份', target, '张伟切换到 %s 的界面（只读）' % target)
            c.commit()
        finally:
            c.close()
        return self._json({'ok': True, 'token': tk, 'user': target, 'ro': 1, 'actor': '张伟'})

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _send_file(self, body, fname, mime):
        from urllib.parse import quote as _uq
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + _uq(fname))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        try:
            if isinstance(obj, dict):
                obj = dict(obj)
                obj['rev'] = REV['n']
        except Exception:
            pass
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str))

    def _body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            raw = self.rfile.read(n) if n else b'{}'
            return json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            return {}

    def _sess(self):
        tk = (self.headers.get('X-Token') or '').strip()
        if not tk:
            # SSE(EventSource) 和轮询没法带请求头 -> 允许 ?t=<token>
            try:
                from urllib.parse import urlsplit, parse_qs
                _q = parse_qs(urlsplit(self.path).query)
                tk = (_q.get('t') or [''])[0].strip()
            except Exception:
                tk = ''
        if not tk:
            return None
        s = SESS.get(tk)
        if not s:
            return None
        if s.get('exp', 0) < _now_ts():
            SESS.pop(tk, None)
            return None
        return s

    def _raw_user(self):
        u = self.headers.get('X-User') or ''
        try:
            from urllib.parse import unquote
            u = unquote(u)
        except Exception:
            pass
        return (u or '').strip()

    def _user(self):
        s = self._sess()
        if s:
            return s.get('as') or s.get('uname') or ''
        return self._raw_user() or '张伟'

    MUST_SET_ALLOW = ('/api/login', '/api/logout', '/api/me', '/api/set_pwd',
                      '/api/rev', '/api/stream', '/api/login_users')

    def _must_set(self):
        """密码被重置/还没设 → 必须先设密码才能用系统"""
        s = self._sess()
        if not s:
            return False
        un = (s.get('uname') or '')
        if not un:
            return False
        try:
            c = conn()
            try:
                r = c.execute('SELECT pwd_hash, IFNULL(must_set,0) AS ms FROM users WHERE uname=?', (un,)).fetchone()
            finally:
                c.close()
        except Exception:
            return False
        if not r:
            return False
        return int(r['ms'] or 0) == 1

    def _must_set_guard(self, path):
        if path in self.MUST_SET_ALLOW:
            return None
        if self._must_set():
            return self._json({'ok': False, 'must_set': 1,
                               'error': '请先设置你的登录密码，设好才能使用系统'}, 403)
        return None

    def _sess_user(self):
        """只认登录令牌里的身份，不做免密兜底 —— 危险操作用它"""
        s = self._sess()
        if not s:
            return ''
        return (s.get('as') or s.get('uname') or '')

    def _guard(self):
        """登录闸门：有 token 放行；没 token 但该人还没设密码 → 免密放行"""
        if self._sess():
            return None
        xu = self._raw_user()
        if xu and not user_has_pwd(xu):
            return None
        return self._json({'error': '请先登录', 'need_login': 1}, 401)

    def _ro_guard(self, path):
        s = self._sess()
        if s and s.get('ro') and path not in RO_ALLOW:
            return self._json({'error': '你正在以「%s」的身份查看（只读），不能修改任何数据。需要操作请切回张伟本人。'
                               % (s.get('as') or ''), 'readonly': 1}, 403)
        return None

    def do_GET(self):
        try:
            return self._do_GET()
        except Exception as e:
            import traceback; traceback.print_exc()
            return self._json({'error': str(e)}, 500)

    def _do_GET(self):
        u = urlparse(self.path)
        path = u.path
        qs = parse_qs(u.query)
        if path not in OPEN_GET and not path.startswith('/api/login'):
            _ms = self._must_set_guard(path)
            if _ms is not None:
                return _ms
            _g = self._guard()
            if _g is not None:
                return _g
        if path == '/api/login_users':
            c = conn()
            try:
                rows = c.execute('SELECT uname, pwd_hash, note FROM users ORDER BY id').fetchall()
                out = []
                for r in rows:
                    out.append({'uname': r['uname'], 'has_pwd': bool((r['pwd_hash'] or '').strip()),
                                'role': r['note'] or ''})
                return self._json(out)
            finally:
                c.close()
        if path == '/api/me':
            s = self._sess()
            if not s:
                xu = self._raw_user()
                if xu and not user_has_pwd(xu):
                    return self._json({'user': xu, 'ro': 0, 'actor': '', 'anon': 1,
                                       'need_pwd': 0, 'must_set': 1})
                return self._json({'error': '未登录'}, 401)
            uu = s.get('as') or s.get('uname')
            ur = user_row(uu) or {}
            return self._json({'user': uu, 'ro': 1 if s.get('ro') else 0,
                               'actor': s.get('uname') or '', 'anon': 0,
                               'need_pwd': 1 if (ur.get('pwd_hash') or '').strip() else 0,
                               'must_set': 0 if (ur.get('pwd_hash') or '').strip() else 1})
        if path in ('/', '/index.html'):
            if not os.path.exists(UI):
                return self._send(404, 'UI missing', 'text/plain; charset=utf-8')
            return self._send(200, io.open(UI, encoding='utf-8').read(), 'text/html; charset=utf-8')
        if path == '/api/now':
            # 服务器时间（北京时间 UTC+8）：给前端对时用，不依赖任何客户端时钟/时区
            import time as _t2, datetime as _dt2
            _ms = int(_t2.time() * 1000)
            _bj = _dt2.datetime.fromtimestamp(_ms / 1000.0,
                                             _dt2.timezone(_dt2.timedelta(hours=8)))
            return self._json({'ok': True, 'ts': _ms, 'tz': 'Asia/Shanghai',
                               'str': _bj.strftime('%Y-%m-%d %H:%M:%S')})
        if path == '/api/rev':
            try:
                st = os.stat(UI)
                return self._json({'ui': '%d-%d' % (int(st.st_mtime), st.st_size), 'data': REV['n']})
            except Exception:
                return self._json({'ui': 'na', 'data': REV['n']})
        if path == '/api/stream':
            # SSE：数据一改立刻推给所有在线页面
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'keep-alive')
                self.send_header('X-Accel-Buffering', 'no')
                self.end_headers()
            except Exception:
                return
            q = queue.Queue()
            with REV_LOCK:
                REV_WAITERS.append(q)
                n0 = REV['n']
            try:
                self.wfile.write(('data: %d\n\n' % n0).encode('utf-8'))
                self.wfile.flush()
                while True:
                    try:
                        n = q.get(timeout=4)
                        self.wfile.write(('data: %d\n\n' % n).encode('utf-8'))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b': ping\n\n')
                        self.wfile.flush()
            except Exception:
                pass
            finally:
                with REV_LOCK:
                    try:
                        REV_WAITERS.remove(q)
                    except ValueError:
                        pass
            return
        if path == '/api/rates_latest':
            _c = conn()
            try:
                _pairs = latest_rates(_c)
                _mm = get_min_margin(_c)
            finally:
                _c.close()
            return self._json({'pairs': _pairs, 'min_margin': _mm, 'ccy_by_country': CCY_BY_COUNTRY,
                               'currs': CURRS})
        if path == '/api/quote_cfg':
            _c = conn()
            try:
                return self._json({'min_margin': get_min_margin(_c), 'mgr': list(Q_MGR),
                                   'ccy_by_country': CCY_BY_COUNTRY, 'pairs': latest_rates(_c)})
            finally:
                _c.close()
        if path == '/api/meta':
            _c = conn()
            try:
                _psa, _pfl, _pst = get_perm(_c)
            finally:
                _c.close()
            return self._json({
                'countries': COUNTRIES, 'sources': SOURCES, 'grades': GRADES,
                'lead_st': LEAD_ST, 'close_reasons': CLOSE_REASONS, 'stages': STAGES,
                'ptypes': PTYPES, 'currs': CURRS, 'incoterms': INCOTERMS, 'pay_terms': PAY_TERMS,
                'quote_st': QUOTE_ST, 'contract_st': CONTRACT_ST, 'prod_st': PROD_ST,
                'po_st': PO_ST, 'ib_st': IB_ST, 'out_st': OUT_ST, 'ship_st': SHIP_ST, 'pay_st': PAY_ST,
                'pay_methods': PAY_METHODS, 'payout_st': PAYOUT_ST, 'roles': ROLES, 'review_steps': REVIEW_STEPS,
                'see_all': _psa, 'full': _pfl, 'share_to_staff': _pst,
                'tables': {k: v for k, v in TABLES.items()},
                'quote_in_allow': QUOTE_IN_ALLOW, 'quote_ro': QUOTE_RO,
                   'audit_tbls': AUDIT_TBLS, 'audit_allow': AUDIT_ALLOW,
            })
        if path == '/api/dash':
            uu = (qs.get('u', ['']) or [''])[0] or self._user()
            return self._json(build_dash(uu))
        if path == '/api/summary':
            c = conn()
            try:
                return self._json(summary(c))
            finally:
                c.close()
        if path == '/api/weekly':
            me = self._sess_user()
            if not me:
                return self._json({'ok': False, 'error': '请先登录'}, 401)
            who = ((qs.get('u') or [''])[0] or '').strip() or me
            if who not in _wk_people(me):
                return self._json({'ok': False, 'error': '只能看本人或下属的周报'}, 403)
            d0, d1 = _wk_window(qs)
            c = conn()
            try:
                D = weekly_data(c, who, d0, d1)
            finally:
                c.close()
            D['people'] = _wk_people(me)
            D['me'] = me
            return self._json(D)
        if path == '/api/weekly_export':
            me = self._sess_user()
            if not me:
                return self._json({'ok': False, 'error': '请先登录'}, 401)
            who = ((qs.get('u') or [''])[0] or '').strip() or me
            if who not in _wk_people(me):
                return self._json({'ok': False, 'error': '只能看本人或下属的周报'}, 403)
            d0, d1 = _wk_window(qs)
            try:
                body, fn = weekly_xlsx(who, d0, d1)
                return self._send_file(body, fn,
                                       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            except Exception as e:
                return self._json({'ok': False, 'error': '导出失败：%s' % e}, 500)
        if path == '/api/logs':
            if not _has_perm(self._user(), 'logs'):
                return self._json({'ok': False, 'error': '「操作日志」不在你的职责范围内'}, 403)
            c = conn()
            try:
                rs = c.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 300').fetchall()
                return self._json([row2dict(r) for r in rs])
            finally:
                c.close()
        if path == '/api/perm':
            user = self._user()
            c = conn()
            try:
                sa, fl, st = get_perm(c)
                me = next((x for x in ROLES if x['uname'] == user), None)
                can_edit = can_edit_perm(c, user)
                return self._json({'ok': True, 'see_all': sa, 'full': fl, 'share_to_staff': st,
                                   'contract_see_all': contract_see_all(c),
                                   'all_users': [x['uname'] for x in ROLES], 'can_edit': can_edit})
            finally:
                c.close()
        if path == '/api/share':
            cid = int((qs.get('cid') or ['0'])[0] or 0)
            user = self._user()
            c = conn()
            try:
                if not can_see_customer(c, cid, user):
                    return self._json({'ok': False, 'error': '没有权限'}, 403)
                rows = c.execute('SELECT grantee, level FROM customer_share WHERE customer_id=?', (cid,)).fetchall()
                return self._json({
                    'ok': True,
                    'owner': _owner_of(c, cid),
                    'shared': [{'user': r['grantee'], 'level': r['level']} for r in rows],
                    'can_share': can_share_customer(c, cid, user),
                    'targets': share_targets_for(c, cid, user),
                })
            finally:
                c.close()
        if path == '/api/attach':
            _t = (qs.get('tbl') or [''])[0]
            _r = (qs.get('rid') or ['0'])[0]
            _c = conn()
            try:
                return self._json(att_list(_c, _t, _r))
            finally:
                _c.close()
        _am = re.match(r'^/api/attach/(\d+)$', path)
        if _am:
            _aid = int(_am.group(1))
            _c = conn()
            try:
                _row = _c.execute('SELECT * FROM attachments WHERE id=?', (_aid,)).fetchone()
            finally:
                _c.close()
            if not _row:
                return self._json({'error': 'not found'}, 404)
            _row = row2dict(_row)
            _fp = att_abs(_row.get('path') or '')
            if not _fp or not os.path.exists(_fp):
                return self._json({'error': '文件已不在本机磁盘上'}, 404)
            with open(_fp, 'rb') as _f:
                _raw = _f.read()
            _dl = (qs.get('dl') or ['0'])[0] == '1'
            _mime = _row.get('mime') or 'application/octet-stream'
            _nm = _row.get('name') or 'file'
            from urllib.parse import quote as _q
            _disp = ('attachment' if _dl else 'inline')
            try:
                _nm.encode('ascii')
                _cd = "%s; filename=\"%s\"" % (_disp, _nm.replace('"', ''))
            except UnicodeEncodeError:
                _cd = "%s; filename*=UTF-8''%s" % (_disp, _q(_nm))
            self.send_response(200)
            self.send_header('Content-Type', _mime)
            self.send_header('Content-Length', str(len(_raw)))
            self.send_header('Content-Disposition', _cd)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(_raw)
            except Exception:
                pass
            return
        if path == '/api/opp_remind':
            c = conn()
            try:
                _u = self._user()
                _pr = next((x.get('perms') or [] for x in ROLES if x.get('uname') == _u), [])
                if 'opps' not in _pr and '*' not in _pr:
                    return self._json({'due': [], 'n': 0, 'need': False})
                allf = _u in ('熊丽君', '张伟')
                due = opp_remind_due(c, _u, allf)
                last = opp_remind_last(c, _u)
                need = False
                hours = 999
                if due:
                    if not last:
                        need = True
                    else:
                        try:
                            lt = datetime.strptime(last[:16], '%Y-%m-%d %H:%M')
                            hours = (datetime.now() - lt).total_seconds() / 3600.0
                            need = hours >= LEAD_REMIND_HOURS
                        except Exception:
                            need = True
                return self._json({'due': due, 'n': len(due), 'need': need,
                                   'last_at': last, 'hours': round(hours, 1), 'all': allf})
            finally:
                c.close()
        if path == '/api/cust_remind':
            c = conn()
            try:
                _u = self._user()
                _pr = next((x.get('perms') or [] for x in ROLES if x.get('uname') == _u), [])
                if 'customers' not in _pr and '*' not in _pr:
                    return self._json({'due': [], 'n': 0, 'need': False})
                due = cust_remind_due(c, _u)
                last = cust_remind_last(c, _u)
                need = False
                hours = 999
                if due:
                    if not last:
                        need = True
                    else:
                        try:
                            lt = datetime.strptime(last[:16], '%Y-%m-%d %H:%M')
                            hours = (datetime.now() - lt).total_seconds() / 3600.0
                            need = hours >= LEAD_REMIND_HOURS
                        except Exception:
                            need = True
                return self._json({'due': due, 'n': len(due), 'need': need,
                                   'last_at': last, 'hours': round(hours, 1)})
            finally:
                c.close()
        if path == '/api/lead_remind':
            c = conn()
            try:
                _u = self._user()
                _pr = next((x.get('perms') or [] for x in ROLES if x.get('uname') == _u), [])
                if 'leads' not in _pr and '*' not in _pr:
                    return self._json({'due': [], 'n': 0, 'need': False})
                if _u not in LEAD_REMIND_WHO:
                    return self._json({'due': [], 'n': 0, 'need': False})
                due = lead_remind_due(c)
                last = lead_remind_last(c, _u)
                need = False
                hours = 999
                if due:
                    if not last:
                        need = True
                    else:
                        try:
                            lt = datetime.strptime(last[:16], '%Y-%m-%d %H:%M')
                            hours = (datetime.now() - lt).total_seconds() / 3600.0
                            need = hours >= LEAD_REMIND_HOURS
                        except Exception:
                            need = True
                return self._json({'due': due, 'n': len(due), 'need': need,
                                   'last_at': last, 'hours': round(hours, 1)})
            finally:
                c.close()
        if path == '/api/fee_tpl':
            c = conn()
            try:
                have = set()
                _q = (qs.get('quote_id') or [''])[0]
                if _q:
                    for r in c.execute('SELECT dept, name FROM quote_items WHERE quote_id=?',
                                       (int(_q),)).fetchall():
                        have.add(((r['dept'] or ''), (r['name'] or '')))
                return self._json([{'dept': d, 'name': n, 'spec': s, 'note': k,
                                    'has': ((d, n) in have)} for d, n, s, k in FEE_TPL])
            finally:
                c.close()
        if path == '/api/quote_flags':
            c = conn()
            try:
                who = self._user()
                rows = c.execute('''
                    SELECT q.id, q.quote_no, q.amount, q.currency, q.fin_note, q.fin_by, q.fin_at,
                           q.customer_id, cu.name_en AS cname, cu.owner AS cu_owner, p.proj_no AS proj_no
                      FROM quotes q
                      LEFT JOIN customers cu ON cu.id = q.customer_id
                      LEFT JOIN projects  p  ON p.id  = q.proj_id
                     WHERE q.fin_flag = \'1\'
                     ORDER BY q.id DESC''').fetchall()
                vis = []
                for r in rows:
                    d = dict(r)
                    if who in ('张伟', '熊丽君', '高振永', '夏丽珍') or (d.get('cu_owner') or '') == who:
                        vis.append(d)
                return self._json(vis)
            finally:
                c.close()
        m = re.match(r'^/api/(\w+)(?:/(\d+))?$', path)
        if m and m.group(1) in GATE_READ:
            _rb = read_block(self._user(), m.group(1))
            if _rb:
                return self._json(_rb, 403)
        if m:
            tbl, rid = m.group(1), m.group(2)
            if tbl not in TABLES:
                return self._json({'error': 'no table ' + tbl}, 404)
            if tbl == 'purchases' and self._user() not in PUR_SEE:
                return self._json({'error': '采购单只有采购、总经理、技术、财务能看'}, 403)
            c = conn()
            try:
                if rid:
                    d = detail(c, tbl, int(rid), self._user())
                    if d is None:
                        return self._json({'error': 'not found'}, 404)
                    return self._json(d)
                return self._json(list_rows(c, tbl, (qs.get('q') or [''])[0], self._user()))
            finally:
                c.close()
        return self._json({'error': 'bad path'}, 404)

    def do_POST(self):
        try:
            return self._do_POST()
        except Exception as e:
            import traceback; traceback.print_exc()
            return self._json({'error': str(e)}, 500)

    def _do_POST(self):
        u = urlparse(self.path)
        path = u.path
        if path not in OPEN_POST:
            _g = self._guard()
            if _g is not None:
                return _g
            _ro = self._ro_guard(path)
            if _ro is not None:
                return _ro
            _ms = self._must_set_guard(path)
            if _ms is not None:
                return _ms
        user = self._user()
        if path == '/api/login':
            return self._api_login()
        if path == '/api/logout':
            tk = (self.headers.get('X-Token') or '').strip()
            SESS.pop(tk, None)
            return self._json({'ok': True})
        if path == '/api/set_pwd':
            return self._api_set_pwd()
        if path == '/api/pwd_reset':
            return self._api_pwd_reset()
        if path == '/api/admin/switch':
            return self._api_switch()
        if path == '/api/attach':
            try:
                data = self._body()
                _tbl = (data.get('tbl') or '').strip()
                _rid = int(data.get('rid') or 0)
                if _tbl:
                    _wb = write_block(self._user(), _tbl)
                    if _wb:
                        return self._json(_wb, 403)
                _name = (data.get('name') or 'file').strip() or 'file'
                _mime = data.get('mime') or ''
                _b64 = data.get('data') or ''
                if _b64.startswith('data:') and ',' in _b64:
                    _b64 = _b64.split(',', 1)[1]
                import base64 as _b64mod
                _raw = _b64mod.b64decode(_b64)
                if not _tbl or not _rid:
                    return self._json({'ok': False, 'error': '缺参数'}, 400)
                if _tbl not in TABLES:
                    return self._json({'ok': False, 'error': '未知表'}, 400)
                if len(_raw) > ATT_MAX:
                    return self._json({'ok': False, 'error': '单个文件不能超过 200MB'}, 400)
                _c = conn()
                try:
                    _aid, _fp = att_save(_c, _tbl, _rid, _name, _raw, _mime, user)
                    log(_c, user, '上传附件', '%s#%s' % (_tbl, _rid), _name)
                    _c.commit()
                finally:
                    _c.close()
                return self._json({'ok': True, 'id': _aid, 'name': _name, 'size': len(_raw)})
            except Exception as e:
                import traceback; traceback.print_exc()
                return self._json({'ok': False, 'error': str(e)}, 400)
        if path == '/api/quote_appr':
            data = self._body()
            c = conn()
            try:
                _e, _code = quote_appr(c, int(data.get('id') or 0), (data.get('action') or '').strip(),
                                       data.get('note') or '', user)
                if _e:
                    return self._json(_e, _code)
                log(c, user, '报价审批', 'quotes#%s' % data.get('id'), '%s %s' % (data.get('action'), (data.get('note') or '')[:60]))
                c.commit()
                _row = c.execute('SELECT * FROM quotes WHERE id=?', (int(data.get('id') or 0),)).fetchone()
                _ac = None
                if (data.get('action') or '') == 'effect' and _row and ((_row['appr'] or '') == Q_DONE):
                    try:
                        _ac = auto_contract(c, int(_row['id']), user)
                    except Exception as _e:
                        import traceback; traceback.print_exc()
                return self._json({'ok': True, 'row': dict(_row) if _row else None, 'auto_contract': _ac})
            finally:
                c.close()
        if path == '/api/quote_flag':
            data = self._body()
            c = conn()
            try:
                qid = int(data.get('id') or 0)
                _flag = '1' if str(data.get('flag') or '') in ('1', 'true', 'True', 'on') else '0'
                _note = (data.get('note') or '').strip()[:200]
                if user not in QUOTE_MARK:
                    return self._json({'ok': False, 'error': '只有财务（夏丽珍）和总经理可以给报价单做标记'}, 403)
                r = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
                if not r:
                    return self._json({'ok': False, 'error': '报价单不存在'}, 404)
                if _flag == '1' and not _note:
                    return self._json({'ok': False, 'error': '标记要写一句原因，业务员才知道改哪里'}, 400)
                ts = nowstr()
                if _flag == '1':
                    c.execute('UPDATE quotes SET fin_flag=?, fin_note=?, fin_by=?, fin_at=?, updated=? WHERE id=?',
                              ('1', _note, user, ts, ts, qid))
                    log(c, user, '财务标记', 'quotes#%d' % qid, _note)
                else:
                    c.execute('UPDATE quotes SET fin_flag=?, fin_note=?, fin_by=?, fin_at=?, updated=? WHERE id=?',
                              ('0', '', '', ts, ts, qid))
                    log(c, user, '取消财务标记', 'quotes#%d' % qid, '')
                c.commit()
                _row = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
                return self._json({'ok': True, 'row': dict(_row) if _row else None})
            finally:
                c.close()
        if path == '/api/export':
            data = self._body()
            _t = (data.get('tbl') or '').strip()
            _f = (data.get('fmt') or 'xlsx').strip()
            _title = (data.get('title') or _t).strip()
            _cols = data.get('cols') or []
            _q = (data.get('q') or '').strip()
            _qt = (data.get('qt') or '').strip()
            if _f not in ('xlsx', 'docx', 'pdf'):
                return self._json({'ok': False, 'error': '不支持的格式'}, 400)
            if not isinstance(_cols, list) or not _cols:
                return self._json({'ok': False, 'error': '没有可导出的列'}, 400)
            _cols = [{'k': str(x.get('k') or ''), 't': str(x.get('t') or x.get('k') or '')}
                     for x in _cols if isinstance(x, dict) and x.get('k')]
            if not _cols:
                return self._json({'ok': False, 'error': '没有可导出的列'}, 400)
            c = conn()
            try:
                if _t == 'logs':
                    _rs = c.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 5000').fetchall()
                    _rows = [row2dict(x) for x in _rs]
                    if _q:
                        _ql = _q.lower()
                        _rows = [x for x in _rows if any(_ql in str(v).lower() for v in x.values())]
                else:
                    if _t not in TABLES:
                        return self._json({'ok': False, 'error': '未知表'}, 400)
                    _rb = read_block(user, _t)
                    if _rb:
                        return self._json(_rb, 403)
                    _rows = list_rows(c, _t, _q, user)
                    if _t == 'quotes' and _qt in ('对内', '对外'):
                        _win = (_qt == '对内')
                        _rows = [x for x in _rows if ((x.get('qscope') or '') == '对内') == _win]
                    _ex_resolve(c, _rows)
            finally:
                c.close()
            try:
                import traceback as _tbx
                _body, _fname = build_export(_t, _rows, _cols, _title, _f)
            except Exception as _e:
                import traceback; traceback.print_exc()
                return self._json({'ok': False, 'error': '生成失败：%s' % _e}, 500)
            _mime = {'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                     'pdf': 'application/pdf'}[_f]
            return self._send_file(_body, _fname, _mime)
        if path == '/api/audit':
            data = self._body()
            c = conn()
            try:
                _tbl = (data.get('tbl') or '').strip()
                _rid = int(data.get('id') or 0)
                _act = (data.get('action') or 'pass').strip()
                if _tbl not in AUDIT_TBLS:
                    return self._json({'ok': False, 'error': '这个单据不需要审核'}, 400)
                if not _rid:
                    return self._json({'ok': False, 'error': '缺参数'}, 400)
                if user not in AUDIT_ALLOW:
                    return self._json({'ok': False, 'error': '你没有审核权限'}, 403)
                _r = c.execute('SELECT * FROM %s WHERE id=?' % _tbl, (_rid,)).fetchone()
                if not _r:
                    return self._json({'ok': False, 'error': '单据不存在'}, 404)
                _row = row2dict(_r)
                _who = (_row.get('auditor') or '').strip()
                if _act == 'pass':
                    if _who:
                        return self._json({'ok': False, 'error': '这张单已经审核过了（%s）' % _who}, 400)
                    c.execute('UPDATE %s SET auditor=?, audit_at=? WHERE id=?' % _tbl,
                              (user or '', nowstr(), _rid))
                    if _tbl == 'payments_out':
                        # 审核通过 = 财务确认到账，状态直接置「已确认」并回写采购单已付
                        c.execute("UPDATE payments_out SET status='已确认', updated=? WHERE id=?", (nowstr(), _rid))
                        try:
                            if _row.get('po_id'): po_sync(c, _row.get('po_id'))
                        except Exception as _e:
                            print('po_sync skip: %s' % _e)
                    elif _tbl == 'payments':
                        _st = pay_status_for(c, _row.get('proj_id'), _row.get('amount'))
                        c.execute("UPDATE payments SET status=?, updated=? WHERE id=?", (_st, nowstr(), _rid))
                    elif _tbl == 'inbounds':
                        c.execute("UPDATE inbounds SET status='已入库', updated=? WHERE id=?", (nowstr(), _rid))
                        if (_row.get('po_id') or '').strip():
                            c.execute("UPDATE purchases SET status='已入库', updated=? WHERE id=?", (nowstr(), _row.get('po_id')))
                    elif _tbl == 'outbounds':
                        c.execute("UPDATE outbounds SET status='已出库', updated=? WHERE id=?", (nowstr(), _rid))
                    elif _tbl == 'purchases':
                        if (_row.get('status') or '') in ('', '待下单'):
                            c.execute("UPDATE purchases SET status='已下单', updated=? WHERE id=?", (nowstr(), _rid))
                    log(c, user, '审核通过', '%s#%s' % (_tbl, _rid), _row.get('po_no') or _row.get('in_no') or _row.get('out_no') or _row.get('ship_no') or _row.get('pay_no') or '')
                else:
                    if user != '张伟':
                        return self._json({'ok': False, 'error': '只有张伟能撤销审核'}, 403)
                    if not _who:
                        return self._json({'ok': False, 'error': '这张单还没审核'}, 400)
                    c.execute('UPDATE %s SET auditor=?, audit_at=? WHERE id=?' % _tbl, ('', '', _rid))
                    if _tbl == 'payments_out':
                        c.execute("UPDATE payments_out SET status='待确认', updated=? WHERE id=?", (nowstr(), _rid))
                        try:
                            if _row.get('po_id'): po_sync(c, _row.get('po_id'))
                        except Exception as _e:
                            print('po_sync skip: %s' % _e)
                    elif _tbl == 'payments':
                        c.execute("UPDATE payments SET status='待确认', updated=? WHERE id=?", (nowstr(), _rid))
                    elif _tbl == 'inbounds':
                        c.execute("UPDATE inbounds SET status='待入库', updated=? WHERE id=?", (nowstr(), _rid))
                        _po = (_row.get('po_id') or '').strip()
                        if _po:
                            _n = c.execute("SELECT COUNT(*) n FROM inbounds WHERE po_id=? AND status='已入库' AND id<>?", (_po, _rid)).fetchone()['n']
                            if not _n:
                                c.execute("UPDATE purchases SET status='在途', updated=? WHERE id=?", (nowstr(), _po))
                    elif _tbl == 'outbounds':
                        c.execute("UPDATE outbounds SET status='待出库', updated=? WHERE id=?", (nowstr(), _rid))
                    elif _tbl == 'purchases':
                        if (_row.get('status') or '') == '已下单':
                            c.execute("UPDATE purchases SET status='待下单', updated=? WHERE id=?", (nowstr(), _rid))
                    log(c, user, '撤销审核', '%s#%s' % (_tbl, _rid), _who)
                c.commit()
                _r2 = c.execute('SELECT * FROM %s WHERE id=?' % _tbl, (_rid,)).fetchone()
                return self._json({'ok': True, 'row': row2dict(_r2)})
            finally:
                c.close()
        if path == '/api/quote_min_margin':
            data = self._body()
            c = conn()
            try:
                if user != '张伟':
                    return self._json({'ok': False, 'error': '只有总经理能改最低毛利率'}, 403)
                v = _f(data.get('min_margin'), None)
                if v is None or v < 0 or v > 95:
                    return self._json({'ok': False, 'error': '最低毛利率要在 0~95 之间'}, 400)
                val = set_min_margin(c, v)
                log(c, user, '设置', 'min_margin', '最低毛利率改为 %s%%' % val)
                c.commit()
                return self._json({'ok': True, 'min_margin': float(val)})
            finally:
                c.close()
        if path == '/api/parse':
            try:
                import base64 as _b64, tempfile
                data = self._body()
                b64 = data.get('data') or ''
                name = data.get('name') or 'upload'
                if b64.startswith('data:') and ',' in b64:
                    b64 = b64.split(',', 1)[1]
                raw = _b64.b64decode(b64)
                if len(raw) > 30 * 1024 * 1024:
                    return self._json({'kind': 'error', 'error': '文件超过 30MB'}, 400)
                ext = os.path.splitext(name)[1].lower() or '.bin'
                tmpdir = os.path.join(tempfile.gettempdir(), '_ltcup')
                os.makedirs(tmpdir, exist_ok=True)
                tmp = os.path.join(tmpdir, 'up_%d_%d%s' % (os.getpid(), int(time.time() * 1000), ext))
                with open(tmp, 'wb') as f:
                    f.write(raw)
                import ltc_parse
                r = ltc_parse.parse_any(tmp)
                r['filename'] = name
                r['fsize'] = len(raw)
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                return self._json(r)
            except Exception as e:
                return self._json({'kind': 'error', 'error': str(e)}, 500)
        if path == '/api/contract_parse':
            try:
                import base64 as _b64, tempfile
                _d = self._body()
                _b64s = _d.get('data') or ''
                _nm = _d.get('name') or 'contract'
                if _b64s.startswith('data:') and ',' in _b64s:
                    _b64s = _b64s.split(',', 1)[1]
                _raw = _b64.b64decode(_b64s)
                if len(_raw) > 30 * 1024 * 1024:
                    return self._json({'kind': 'error', 'error': '文件超过 30MB'}, 400)
                _ext = os.path.splitext(_nm)[1].lower() or '.bin'
                _td = os.path.join(tempfile.gettempdir(), '_ltcup')
                os.makedirs(_td, exist_ok=True)
                _tmp = os.path.join(_td, 'ct_%d_%d%s' % (os.getpid(), int(time.time() * 1000), _ext))
                with open(_tmp, 'wb') as _f:
                    _f.write(_raw)
                import ltc_contract_parse
                _r = ltc_contract_parse.parse_contract(_tmp)
                _r['filename'] = _nm
                _r['fsize'] = len(_raw)
                try:
                    os.remove(_tmp)
                except Exception:
                    pass
                return self._json(_r)
            except Exception as _e:
                import traceback
                traceback.print_exc()
                return self._json({'kind': 'error', 'error': str(_e)}, 500)
        if path == '/api/wk_save':
            me = self._sess_user()
            if not me:
                return self._json({'ok': False, 'error': '请先登录'}, 401)
            b = self._body()
            who = (b.get('u') or me).strip() or me
            if who != me and me != '张伟':
                return self._json({'ok': False, 'error': '只能填本人周报'}, 403)
            d0 = (b.get('d0') or '').strip()
            d1 = (b.get('d1') or '').strip()
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', d0) or not re.match(r'^\d{4}-\d{2}-\d{2}$', d1):
                return self._json({'ok': False, 'error': '统计区间不合法'}, 400)
            items = b.get('items') or {}
            tails = b.get('tails') or {}
            now = nowstr()
            n = 0
            c = conn()
            try:
                _wk_ensure(c)
                for k, v in list(items.items()) + list(tails.items()):
                    if not re.match(r'^(tail[123]|[0-9]{1,2})$', str(k)):
                        continue
                    v = ({"cur": v} if isinstance(v, str) else (v or {}))
                    _cu = str(v.get('cur') or '').strip()
                    if _cu and _cu == str(v.get('auto') or '').strip():
                        _cu = ''
                    c.execute("INSERT INTO weekly_rep(person,d0,d1,k,cur,rate,status,block,updated,updated_by) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(person,d0,d1,k) DO UPDATE SET "
                              "cur=excluded.cur, rate=excluded.rate, status=excluded.status, "
                              "block=excluded.block, updated=excluded.updated, updated_by=excluded.updated_by",
                              (who, d0, d1, str(k), _cu, str(v.get('rate') or ''),
                               str(v.get('status') or ''), str(v.get('block') or ''), now, me))
                    n += 1
                c.commit()
                log(c, me, '修改', '周报', '%s %s~%s 共 %d 项' % (who, d0, d1, n))
            finally:
                c.close()
            bump()
            return self._json({'ok': True, 'saved': n})

        if path == '/api/seed':
            if self._sess_user() != '张伟':
                return self._json({'ok': False, 'error': '只有张伟能替换系统数据'}, 403)
            _d = self._body()
            if (_d.get('confirm') or '') != '替换全部数据':
                return self._json({'ok': False, 'error': '危险操作：需要二次确认'}, 400)
            _bk = backup_db('before_seed')
            c = conn()
            try:
                seed(c)
                log(c, user, '系统', '载入演示数据', '备份：%s' % os.path.basename(_bk))
                return self._json({'ok': True, 'backup': os.path.basename(_bk)})
            finally:
                c.close()
        if path == '/api/clear':
            if self._sess_user() != '张伟':
                return self._json({'ok': False, 'error': '只有张伟能清空数据'}, 403)
            _d = self._body()
            if (_d.get('confirm') or '') != '清空全部数据':
                return self._json({'ok': False, 'error': '危险操作：需要二次确认'}, 400)
            _bk = backup_db('before_clear')
            c = conn()
            try:
                clear(c)
                log(c, user, '系统', '清空数据', '全部业务数据已清空，备份：%s' % os.path.basename(_bk))
                c.commit()
                return self._json({'ok': True, 'backup': os.path.basename(_bk)})
            finally:
                c.close()
        if path == '/api/perm':
            data = self._body()
            c = conn()
            try:
                me = next((x for x in ROLES if x['uname'] == user), None)
                if not can_edit_perm(c, user):
                    return self._json({'ok': False, 'error': '只有总经理和国贸负责人可以改这个名单'}, 403)
                names = set(x['uname'] for x in ROLES)
                def norm(v):
                    out = []
                    for u in (v or []):
                        u = str(u).strip()
                        if u in names and u not in out: out.append(u)
                    return out
                sa = norm(data.get('see_all'))
                fl = norm(data.get('full'))
                st = norm(data.get('share_to_staff'))
                if user not in fl:
                    return self._json({'ok': False, 'error': '不能把自己（%s）从「能改全部客户」里去掉' % user}, 400)
                for _s in [x['uname'] for x in ROLES if '*' in (x.get('perms') or [])]:
                    if _s not in fl:
                        return self._json({'ok': False, 'error': '不能把%s从「能改全部客户」里去掉' % _s}, 400)
                for u in fl:
                    if u not in sa: sa.append(u)
                if not st: st = ['熊丽君']
                set_perm(c, sa, fl, st)
                csa = norm(data.get('contract_see_all'))
                if not csa:
                    csa = list(CONTRACT_SEE_ALL_DEF)
                for _s in [x['uname'] for x in ROLES if '*' in (x.get('perms') or [])]:
                    if _s not in csa:
                        csa.append(_s)
                _val = json.dumps(csa, ensure_ascii=False)
                _r0 = c.execute('SELECT 1 FROM settings WHERE k=?', ('perm_contract_see_all',)).fetchone()
                if _r0:
                    c.execute('UPDATE settings SET v=? WHERE k=?', (_val, 'perm_contract_see_all'))
                else:
                    c.execute("INSERT INTO settings (k, v) VALUES ('perm_contract_see_all', ?)", (_val,))
                log(c, user, '权限', 'perm', '看全部 %d 人 / 可改 %d 人 / 共享目标 %d 人 / 合同可见 %d 人'
                    % (len(sa), len(fl), len(st), len(csa)))
                c.commit()
                return self._json({'ok': True, 'see_all': sa, 'full': fl, 'share_to_staff': st,
                                   'contract_see_all': csa})
            finally:
                c.close()
        if path == '/api/share':
            data = self._body()
            cid = int(data.get('cid') or 0)
            c = conn()
            try:
                if not can_share_customer(c, cid, user):
                    return self._json({'ok': False, 'error': '没有权限设置该客户的共享'}, 403)
                allowed = set(share_targets_for(c, cid, user))
                owner = _owner_of(c, cid)
                grants = data.get('grantees') or []
                c.execute('DELETE FROM customer_share WHERE customer_id=?', (cid,))
                n = 0
                skipped = []
                for g in grants:
                    u = (g.get('user') or '').strip()
                    lv = (g.get('level') or 'read').strip()
                    if not u: continue
                    if u not in allowed:
                        skipped.append(u); continue
                    if u == owner: continue
                    if lv not in ('read', 'write'): lv = 'read'
                    c.execute('INSERT INTO customer_share(customer_id,grantee,level,created) VALUES(?,?,?,?)',
                              (cid, u, lv, nowstr()))
                    n += 1
                log(c, user, '权限', 'customers#%d' % cid, '设置共享 %d 人' % n)
                c.commit()
                return self._json({'ok': True, 'n': n, 'skipped': skipped})
            finally:
                c.close()
        if path == '/api/opp_remind_ack':
            if self._guard() is not None:
                return
            c = conn()
            try:
                _uu = self._user()
                opp_remind_ack(c, _uu)
                c.commit()
                return self._json({'ok': True, 'at': opp_remind_last(c, _uu)})
            finally:
                c.close()
        if path == '/api/cust_remind_ack':
            if self._guard() is not None:
                return
            c = conn()
            try:
                _uu = self._user()
                cust_remind_ack(c, _uu)
                c.commit()
                return self._json({'ok': True, 'at': cust_remind_last(c, _uu)})
            finally:
                c.close()
        if path == '/api/cust_view':
            if self._guard() is not None:
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
                d = json.loads(self.rfile.read(n).decode() or '{}')
            except Exception:
                return self._json({'ok': False, 'error': '参数错误'}, 400)
            cid = int(d.get('id') or d.get('customer_id') or 0)
            c = conn()
            try:
                u = self._user()
                if not can_see_customer(c, cid, u):
                    return self._json({'ok': False, 'error': '无权查看'}, 403)
                r = c.execute('SELECT viewed_at FROM customers WHERE id=?', (cid,)).fetchone()
                if not r:
                    return self._json({'ok': False, 'error': '客户不存在'}, 404)
                if not (r[0] or '').strip():
                    c.execute('UPDATE customers SET viewed_at=?, viewed_by=? WHERE id=?', (nowstr(), u, cid))
                    c.commit()
                return self._json({'ok': True})
            finally:
                c.close()
        if path == '/api/lead_remind_ack':
            if self._guard() is not None:
                return
            c = conn()
            try:
                _uu = self._user()
                lead_remind_ack(c, _uu)
                c.commit()
                return self._json({'ok': True, 'at': lead_remind_last(c, _uu)})
            finally:
                c.close()
        if path == '/api/lead_view':
            if self._guard() is not None:
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
                d = json.loads(self.rfile.read(n).decode() or '{}')
            except Exception:
                return self._json({'ok': False, 'error': '参数错误'}, 400)
            lid = int(d.get('id') or d.get('lead_id') or 0)
            c = conn()
            try:
                r = c.execute('SELECT viewed_at FROM leads WHERE id=?', (lid,)).fetchone()
                if not r:
                    return self._json({'ok': False, 'error': '线索不存在'}, 404)
                if not (r[0] or '').strip():
                    c.execute('UPDATE leads SET viewed_at=?, viewed_by=? WHERE id=?',
                              (nowstr(), self._user(), lid))
                    c.commit()
                return self._json({'ok': True})
            finally:
                c.close()
        if path == '/api/fee_tpl_apply':
            if self._guard() is not None:
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
                d = json.loads(self.rfile.read(n).decode() or '{}')
            except Exception:
                return self._json({'ok': False, 'error': '参数错误'}, 400)
            who = self._user()
            if who == QUOTE_FIN:
                return self._json({'ok': False, 'error': '成本明细由业务/技术/采购/生产填，财务只核税率'}, 403)
            qid = int(d.get('quote_id') or d.get('id') or 0)
            c = conn()
            try:
                if not c.execute('SELECT 1 FROM quotes WHERE id=?', (qid,)).fetchone():
                    return self._json({'ok': False, 'error': '报价单不存在'}, 404)
                have = set()
                for r in c.execute('SELECT dept, name FROM quote_items WHERE quote_id=?', (qid,)).fetchall():
                    have.add(((r['dept'] or ''), (r['name'] or '')))
                rows = fee_tpl_rows(qid, have)
                for x in rows:
                    c.execute('INSERT INTO quote_items(quote_id,dept,name,spec,qty,unit,amount,note,created,updated)'
                              ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                              (x['quote_id'], x['dept'], x['name'], x['spec'], x['qty'], x['unit'],
                               x['amount'], x['note'], nowstr(), nowstr()))
                if rows:
                    log(c, who, '套用费用清单', 'quotes#%d' % qid, '新增 %d 项待填' % len(rows))
                    quote_items_recalc(c, qid)
                c.commit()
                return self._json({'ok': True, 'n': len(rows), 'skip': len(FEE_TPL) - len(rows)})
            finally:
                c.close()
        if path == '/api/quote_tax':
            if self._guard() is not None:
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
                d = json.loads(self.rfile.read(n).decode() or '{}')
            except Exception:
                return self._json({'ok': False, 'error': '参数错误'}, 400)
            who = self._user()
            if who not in ('夏丽珍', '张伟'):
                return self._json({'ok': False, 'error': '税费由财务（夏丽珍）填，总经理可改'}, 403)
            qid = int(d.get('id') or 0)
            c = conn()
            try:
                row = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
                if not row:
                    return self._json({'ok': False, 'error': '报价单不存在'}, 404)
                tr = d.get('tax_rate')
                tm = str(d.get('tax_manual') or '')
                sets, vals = [], []
                if tr is not None:
                    sets.append('tax_rate=?'); vals.append(str(tr).strip())
                if 'tax_amt' in d and d.get('tax_amt') not in (None, ''):
                    sets.append('tax_amt=?'); vals.append(str(d.get('tax_amt')).strip())
                    tm = '1'
                if tm in ('0', '1'):
                    sets.append('tax_manual=?'); vals.append(tm)
                if not sets:
                    return self._json({'ok': False, 'error': '没有要改的内容'}, 400)
                sets.append('updated=?'); vals.append(nowstr())
                vals.append(qid)
                c.execute('UPDATE quotes SET %s WHERE id=?' % ','.join(sets), vals)
                quote_sync(c, qid)
                log(c, who, '填税费', 'quotes#%d' % qid,
                    '税率 %s%%%s' % (tr if tr is not None else '', '（手填税额）' if tm == '1' else ''))
                c.commit()
                r2 = c.execute('SELECT * FROM quotes WHERE id=?', (qid,)).fetchone()
                return self._json({'ok': True, 'row': dict(r2)})
            finally:
                c.close()
        m = re.match(r'^/api/(\w+)$', path)
        if m and m.group(1) in TABLES:
            tbl = m.group(1)
            _wb = write_block(self._user(), tbl)
            if _wb:
                return self._json(_wb, 403)
            if tbl == 'quote_items' and self._user() == QUOTE_FIN:
                return self._json({'ok': False, 'error': '成本明细由业务/技术/采购/生产填，财务只核税率'}, 403)
            data = self._body()
            c = conn()
            try:
                if tbl == 'quotes':
                    _e, _code = quote_prepare(c, data, user, None)
                    if _e:
                        return self._json(_e, _code)
                rid = create(c, tbl, data, user)
                if tbl == 'leads':
                    sync_a_opp(c, rid, user)
                if tbl in ('contracts', 'payments', 'quotes', 'purchases'):
                    fill_pay_due(c, tbl, rid)
                try:
                    _row = c.execute('SELECT * FROM %s WHERE id=?' % tbl, (rid,)).fetchone()
                    _row = dict(_row) if _row else None
                except Exception:
                    _row = None
                return self._json({'ok': True, 'id': rid, 'row': _row})
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            finally:
                c.close()
        return self._json({'error': 'bad path'}, 404)

    def do_PUT(self):
        try:
            return self._do_PUT()
        except Exception as e:
            import traceback; traceback.print_exc()
            return self._json({'error': str(e)}, 500)

    def _do_PUT(self):
        u = urlparse(self.path)
        _ms = self._must_set_guard(u.path)
        if _ms is not None:
            return _ms
        _g = self._guard()
        if _g is not None:
            return _g
        _ro = self._ro_guard(u.path)
        if _ro is not None:
            return _ro
        m = re.match(r'^/api/(\w+)/(\d+)$', u.path)
        if m and m.group(1) in TABLES:
            tbl, rid = m.group(1), int(m.group(2))
            _wb = write_block(self._user(), tbl)
            if _wb:
                return self._json(_wb, 403)
            data = self._body()
            c = conn()
            try:
                if tbl == 'quotes':
                    _e, _code = quote_prepare(c, data, self._user(), rid)
                    if _e:
                        return self._json(_e, _code)
                update(c, tbl, rid, data, self._user())
                if tbl == 'leads':
                    sync_a_opp(c, rid, self._user())
                if tbl == 'opportunities':
                    _rt = return_to_leads_on_grade(c, rid, self._user())
                    if _rt:
                        _r2 = c.execute('SELECT * FROM opportunities WHERE id=?', (rid,)).fetchone()
                        _r2 = dict(_r2) if _r2 else None
                        return self._json({'ok': True, 'id': rid, 'row': _r2, 'ret': _rt})
                if tbl in ('contracts', 'payments', 'quotes', 'purchases'):
                    fill_pay_due(c, tbl, rid)
                try:
                    _row = c.execute('SELECT * FROM %s WHERE id=?' % tbl, (rid,)).fetchone()
                    _row = dict(_row) if _row else None
                except Exception:
                    _row = None
                return self._json({'ok': True, 'id': rid, 'row': _row})
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            finally:
                c.close()
        return self._json({'error': 'bad path'}, 404)

    def do_DELETE(self):
        try:
            return self._do_DELETE()
        except Exception as e:
            import traceback; traceback.print_exc()
            return self._json({'error': str(e)}, 500)

    def _do_DELETE(self):
        u = urlparse(self.path)
        _ms = self._must_set_guard(u.path)
        if _ms is not None:
            return _ms
        _g = self._guard()
        if _g is not None:
            return _g
        _ro = self._ro_guard(u.path)
        if _ro is not None:
            return _ro
        _am = re.match(r'^/api/attach/(\d+)$', u.path)
        if _am:
            if self._sess_user() != '张伟':
                return self._json({'ok': False, 'error': '只有张伟能删除附件'}, 403)
            _aid = int(_am.group(1))
            _c = conn()
            try:
                _row = _c.execute('SELECT * FROM attachments WHERE id=?', (_aid,)).fetchone()
                if _row:
                    _row = row2dict(_row)
                    try:
                        _fp_del = att_abs(_row.get('path') or '')
                        if _fp_del and os.path.exists(_fp_del):
                            os.remove(_fp_del)
                    except Exception:
                        pass
                    _c.execute('DELETE FROM attachments WHERE id=?', (_aid,))
                    log(_c, self._user(), '删除附件', '%s#%s' % (_row.get('tbl'), _row.get('rid')), _row.get('name') or '')
                    _c.commit()
                return self._json({'ok': True})
            finally:
                _c.close()
        u = urlparse(self.path)
        m = re.match(r'^/api/(\w+)/(\d+)$', u.path)
        if m and m.group(1) in TABLES:
            tbl, rid = m.group(1), int(m.group(2))
            _su = self._sess_user()
            if _su != '张伟' and tbl not in ('quote_items', 'production_items'):
                return self._json({'ok': False, 'error': '只有张伟能删除数据（防止误删 / 恶意删）'}, 403)
            if not _su:
                return self._json({'ok': False, 'error': '请先登录再操作'}, 401)
            _u = self._user()
            c = conn()
            try:
                if tbl == 'quotes':
                    _r = c.execute('SELECT appr, quote_no FROM quotes WHERE id=?', (rid,)).fetchone()
                    if _r:
                        _st = (_r['appr'] or '').strip() or Q_DRAFT
                        if _u not in Q_MGR:
                            return self._json({'ok': False, 'error': '报价单只有熊丽君 / 张伟能删'}, 403)
                        if _st == Q_DONE and _u != '张伟':
                            return self._json({'ok': False, 'error': '这张报价单已生效，只有张伟能删'}, 403)
                _qi_qid = None
                if tbl == 'quote_items':
                    try:
                        _x = c.execute('SELECT quote_id FROM quote_items WHERE id=?', (rid,)).fetchone()
                        if _x and _x['quote_id']:
                            _qi_qid = int(_x['quote_id'])
                    except Exception:
                        pass
                delete(c, tbl, rid, _u)
                if _qi_qid:
                    try:
                        quote_items_recalc(c, _qi_qid)
                        c.commit()
                    except Exception as _e2:
                        print('qi del recalc skip: %s' % _e2)
                return self._json({'ok': True})
            finally:
                c.close()
        return self._json({'error': 'bad path'}, 404)



# ============================================================
#  岗位工作台 /api/dash —— 每个成员一套，按岗位出活
#  金额一律返回数字（已折算 USD），前端 usdTxt() 负责格式化
# ============================================================
def _rows(c, sql, args=()):
    cur = c.execute(sql, args)
    if cur.description is None:
        return []
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _n(x):
    try:
        return float(x or 0)
    except Exception:
        return 0.0


def _usd(a, cur='USD'):
    return usd(a, cur)


def _od(s):
    try:
        return (date.today() - datetime.strptime(s, '%Y-%m-%d').date()).days
    except Exception:
        return None


def _kpi(lb, vl, sub='', cls=''):
    return {'lb': lb, 'vl': vl, 'sub': sub, 'cls': cls}


def _panel(title, cols, rows, more='', empty='暂无数据'):
    return {'title': title, 'cols': cols, 'rows': rows, 'more': more, 'empty': empty}



def _hex_lerp(a, b, t):
    return '#%02X%02X%02X' % tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _overview(c):
    """全链路数据总览 —— 客户→线索→机会→评审→项目→报价→合同→生产→采购→出库发货→回款"""
    def one(sql, args=()):
        r = c.execute(sql, args).fetchone()
        return (r[0] if r else 0) or 0

    def amt(sql, args=()):
        return _n(one(sql, args))

    cus = int(one("SELECT COUNT(*) FROM customers"))
    le = int(one("SELECT COUNT(*) FROM leads"))
    le_a = int(one("SELECT COUNT(*) FROM leads WHERE grade LIKE 'A%'"))
    op = int(one("SELECT COUNT(*) FROM opportunities"))
    op_amt = amt("SELECT SUM(amount) FROM opportunities")
    rv = int(one("SELECT COUNT(*) FROM reviews"))
    pj = int(one("SELECT COUNT(*) FROM projects"))
    pj_amt = amt("SELECT SUM(amount) FROM projects")
    qt = int(one("SELECT COUNT(*) FROM quotes"))
    qt_amt = amt("SELECT SUM(amount) FROM quotes")
    ct = int(one("SELECT COUNT(*) FROM contracts"))
    ct_amt = amt("SELECT SUM(amount) FROM contracts")
    pr = int(one("SELECT COUNT(*) FROM production"))
    pu = int(one("SELECT COUNT(*) FROM purchases"))
    sh = int(one("SELECT COUNT(*) FROM shipments"))
    py = int(one("SELECT COUNT(*) FROM payments"))
    py_amt = amt("SELECT SUM(amount) FROM payments WHERE status IN ('部分回款','已结清')")
    due = ct_amt - py_amt

    BLUE = (0x0A, 0x7C, 0xB3)
    GREEN = (0x23, 0x64, 0x4C)

    raw = [
        ('客户', cus, 'cnt', '家客户'),
        ('线索', le, 'cnt', 'A 类 %d 条' % le_a),
        ('机会点', op_amt, 'amt', '%d 个' % op),
        ('评审', rv, 'cnt', '条记录'),
        ('项目', pj_amt, 'amt', '%d 个' % pj),
        ('报价', qt_amt, 'amt', '%d 份' % qt),
        ('合同', ct_amt, 'amt', '%d 份' % ct),
        ('生产', pr, 'cnt', '张生产单'),
        ('采购', pu, 'cnt', '张采购单'),
        ('发货', sh, 'cnt', '票已发'),
        ('回款', py_amt, 'amt', '%d 笔' % py),
    ]
    n = len(raw) - 1
    out = []
    for i, (lb, v, t, sub) in enumerate(raw):
        out.append({
            'lb': lb, 'v': v, 't': t, 'sub': sub,
            'no': '%02d' % (i + 1),
            'c': _hex_lerp(BLUE, GREEN, i / n if n else 0),
        })
    return {'items': out, 'due': due, 'due_txt': _fmt_wan(due), 'ct_amt': ct_amt, 'py_amt': py_amt,
            'rate': round((py_amt / ct_amt * 100), 1) if ct_amt else 0}


def _fmt_wan(x):
    try:
        x = float(x or 0)
    except Exception:
        return '0'
    if abs(x) >= 1000000:
        return '$%.2fM' % (x / 1000000)
    if abs(x) >= 1000:
        return '$%.0fK' % (x / 1000)
    return '$%d' % x


# ================= 周报 v2（按「外贸部周报」模板 KPI；本人 + 上级） =================
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
# 模板：优先系统目录自带的副本（换机器/上服务器都能用），其次桌面原件，都没有则退化为自建表
_WK_TPL_CANDS = [
    os.environ.get('LTC_WK_TPL') or '',
    os.path.join(_APP_DIR, '外贸部周报_模板.xlsx'),
    os.path.join(_APP_DIR, '外贸部周报.xlsx'),
    os.path.join(_APP_DIR, '..', '外贸部周报_模板.xlsx'),
]
WK_TPL = ''
for _p in _WK_TPL_CANDS:
    if os.path.exists(_p):
        WK_TPL = _p
        break
WK_SHEET = {'张茹滟': '张茹滟', '陈可雨': '陈可雨', '熊丽君': 'June'}
WK_WD = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']


def _wk_wd(s):
    try:
        return WK_WD[datetime.strptime(s, '%Y-%m-%d').weekday()]
    except Exception:
        return ''


def _wk_people(me):
    """我能看谁：本人 / 张伟全部 / 熊丽君（国贸部全员，除张伟）"""
    if me == '张伟':
        return [r['uname'] for r in ROLES]
    if me == '熊丽君':
        return [me] + [r['uname'] for r in ROLES if r['uname'] not in ('张伟', me)]
    return [me]


def _wk_window(qs):
    """默认本周一~本周五（今天之前不算未来）；w=-1 上周；d0/d1 指定"""
    from datetime import timedelta
    a_ = ((qs.get('d0') or [''])[0] or '').strip()
    b_ = ((qs.get('d1') or [''])[0] or '').strip()
    w = ((qs.get('w') or [''])[0] or '').strip()
    td = datetime.now().date()
    mon = td - timedelta(days=td.weekday())
    if w in ('-1', 'last'):
        mon = mon - timedelta(days=7)
    fri = mon + timedelta(days=4)
    if a_:
        try:
            mon = datetime.strptime(a_, '%Y-%m-%d').date()
        except Exception:
            pass
    if b_:
        try:
            fri = datetime.strptime(b_, '%Y-%m-%d').date()
        except Exception:
            pass
    elif not a_ and mon <= td < fri:
        fri = td
    if fri < mon:
        fri = mon
    return mon.strftime('%Y-%m-%d'), fri.strftime('%Y-%m-%d')


def _wk_prev(d0, d1):
    from datetime import timedelta
    a_ = datetime.strptime(d0, '%Y-%m-%d').date()
    b_ = datetime.strptime(d1, '%Y-%m-%d').date()
    return (a_ - timedelta(days=7)).strftime('%Y-%m-%d'), (b_ - timedelta(days=7)).strftime('%Y-%m-%d')


def _wk_scope(who):
    if who in ('熊丽君', '张伟'):
        return [r['uname'] for r in ROLES if r['uname'] != '张伟']
    return [who]


_WK_DOCMAP = {
    'leads':         ('leads', 'lead_no', '线索', None),
    'customers':     ('customers', 'name_en', '客户', None),
    'opportunities': ('opportunities', 'opp_no', '机会点', 'amount'),
    'projects':      ('projects', 'proj_no', '项目', 'amount'),
    'quotes':        ('quotes', 'quote_no', '报价单', 'amount'),
    'contracts':     ('contracts', 'contract_no', '合同', 'amount'),
    'production':    ('production', 'prod_no', '生产单', None),
    'purchases':     ('purchases', 'po_no', '采购单', 'total_amt'),
    'inbounds':      ('inbounds', 'in_no', '入库单', None),
    'outbounds':     ('outbounds', 'out_no', '出库单', None),
    'shipments':     ('shipments', 'ship_no', '发货单', None),
    'payments':      ('payments', 'pay_no', '回款单', 'amount'),
    'payments_out':  ('payments_out', 'pay_no', '付款单', 'amount'),
}


def _wk_money(n, cur=''):
    try:
        v = float(n or 0)
    except Exception:
        v = 0.0
    return ('%s ' % cur + format(v, ',.2f')).strip()


def _wk_metrics(c, who, d0, d1):
    """某人（或负责人全部）在一个区间内的可计算指标"""
    t0, t1 = d0 + ' 00:00:00', d1 + ' 23:59:59'
    sc = _wk_scope(who)
    ph = ','.join(['?'] * len(sc))
    args_sc = tuple(sc)

    def cnt(sql, extra=()):
        r = c.execute(sql, args_sc + tuple(extra)).fetchone()
        return (r['n'] if r else 0) or 0

    def val(sql, extra=()):
        r = c.execute(sql, args_sc + tuple(extra)).fetchone()
        return (r['v'] if r else 0) or 0

    M = {'who': who, 'scope_n': len(sc)}
    # ---- 线索 ----
    M['leads_new'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) "
                         "AND created>=? AND created<=?" % ph, (t0, t1))
    M['leads_valid'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) "
                           "AND created>=? AND created<=? AND IFNULL(status,'')<>'无效关闭'" % ph, (t0, t1))
    M['leads_A'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                       "AND IFNULL(grade,'') LIKE 'A%%'" % ph, (t0, t1))
    M['leads_B'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                       "AND IFNULL(grade,'') LIKE 'B%%'" % ph, (t0, t1))
    M['leads_C'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                       "AND IFNULL(grade,'') LIKE 'C%%'" % ph, (t0, t1))
    M['leads_show'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                          "AND IFNULL(source,'')='展会'" % ph, (t0, t1))
    M['leads_rfq'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                         "AND IFNULL(source,'')='客户主动询盘'" % ph, (t0, t1))
    _r = c.execute("SELECT COUNT(*) n FROM leads WHERE created>=? AND created<=? "
                   "AND IFNULL(owner,'')=''",
                   (t0, t1)).fetchone()
    M['leads_sea'] = (_r['n'] if _r else 0) or 0
    M['leads_move'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) AND updated>=? AND updated<=? "
                          "AND created<?" % ph, (t0, t1, t0))
    # ---- 客户 ----
    M['cust_new'] = cnt("SELECT COUNT(*) n FROM customers WHERE IFNULL(owner,'') IN (%s) "
                        "AND created>=? AND created<=?" % ph, (t0, t1))
    M['cust_prof'] = cnt("SELECT COUNT(*) n FROM customers WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? "
                         "AND IFNULL(name_en,'')<>'' AND IFNULL(country,'')<>'' AND IFNULL(city,'')<>'' "
                         "AND IFNULL(owner,'')<>''" % ph, (t0, t1))
    M['cust_touch'] = cnt("SELECT COUNT(*) n FROM customers WHERE IFNULL(owner,'') IN (%s) "
                          "AND updated>=? AND updated<=? AND created<?" % ph, (t0, t1, t0))
    # ---- 机会点 ----
    M['opps_new'] = cnt("SELECT COUNT(*) n FROM opportunities WHERE IFNULL(owner,'') IN (%s) "
                        "AND created>=? AND created<=? AND IFNULL(ret,'')<>'1'" % ph, (t0, t1))
    M['opps_amt'] = val("SELECT COALESCE(SUM(CAST(amount AS REAL)),0) v FROM opportunities "
                        "WHERE IFNULL(owner,'') IN (%s) AND created>=? AND created<=? AND IFNULL(ret,'')<>'1'" % ph,
                        (t0, t1))
    # ---- 经手单据（logs 新建） ----
    docs = []
    seen = set()
    for r in c.execute("SELECT target,ts FROM logs WHERE IFNULL(user,'') IN (%s) AND action='新建' "
                       "AND ts>=? AND ts<=? AND target LIKE '%%#%%' ORDER BY id" % ph, args_sc + (t0, t1)):
        tl, _, rid = (r['target'] or '').partition('#')
        if not rid.isdigit() or tl not in _WK_DOCMAP:
            continue
        if (tl, rid) in seen:
            continue
        seen.add((tl, rid))
        tb, nof, label, amtf = _WK_DOCMAP[tl]
        try:
            row = c.execute('SELECT * FROM %s WHERE id=?' % tb, (int(rid),)).fetchone()
        except Exception:
            row = None
        if not row:
            continue
        rd = row2dict(row)
        _amt = rd.get(amtf) if amtf else None
        if (_amt in (None, '')) and amtf:
            for _alt in ('total_amt', 'net_amt', 'price'):
                if rd.get(_alt) not in (None, ''):
                    _amt = rd.get(_alt)
                    break
        if (_amt in (None, '')) and tl == 'quotes':
            try:
                _qi = c.execute('SELECT COALESCE(SUM(CAST(amount AS REAL)),0) v, COUNT(*) n '
                                'FROM quote_items WHERE quote_id=?', (int(rid),)).fetchone()
                if _qi and _qi['n']:
                    _amt = _qi['v']
            except Exception:
                pass
        docs.append({'tbl': tl, 'label': label, 'no': rd.get(nof) or ('#' + rid), 'id': int(rid),
                     'amount': _amt, 'cur': rd.get('currency') or '', 'status': rd.get('status') or '',
                     'ts': r['ts']})
    M['docs'] = docs
    M['docs_n'] = len(docs)

    def sum_docs(tbl):
        s = 0.0
        for d in docs:
            if d['tbl'] == tbl and d['amount'] not in (None, ''):
                try:
                    s += float(d['amount'] or 0)
                except Exception:
                    pass
        return s
    M['quotes_n'] = len([d for d in docs if d['tbl'] == 'quotes'])
    M['quotes_amt'] = sum_docs('quotes')
    M['contracts_n'] = len([d for d in docs if d['tbl'] == 'contracts'])
    M['contracts_amt'] = sum_docs('contracts')
    M['pay_n'] = len([d for d in docs if d['tbl'] == 'payments'])
    M['pay_amt'] = sum_docs('payments')

    # 报价审批时效（同一单 新建→审核 的小时差，取平均）
    hrs = []
    for d in docs:
        if d['tbl'] != 'quotes':
            continue
        r = c.execute("SELECT ts FROM logs WHERE target=? AND action IN ('审核','审核通过') ORDER BY id LIMIT 1",
                      ('quotes#%d' % d['id'],)).fetchone()
        if not r:
            continue
        try:
            h = (datetime.strptime(r['ts'], '%Y-%m-%d %H:%M:%S') -
                 datetime.strptime(d['ts'], '%Y-%m-%d %H:%M:%S')).total_seconds() / 3600.0
            if 0 <= h < 24 * 30:
                hrs.append(h)
        except Exception:
            pass
    M['quote_audit_h'] = (sum(hrs) / len(hrs)) if hrs else None

    # 逾期回款客户数 / 金额（按客户归属）
    try:
        r = c.execute("SELECT COUNT(DISTINCT p.customer_id) n, COALESCE(SUM(CAST(p.amount AS REAL)),0) v "
                      "FROM payments p LEFT JOIN customers cu ON cu.id=p.customer_id "
                      "WHERE IFNULL(cu.owner,'') IN (%s) AND IFNULL(p.due_date,'')<>'' AND p.due_date<? "
                      "AND IFNULL(p.status,'')<>'已结清'" % ph, args_sc + (today(),)).fetchone()
        M['ar_overdue_n'] = (r['n'] if r else 0) or 0
        M['ar_overdue_v'] = (r['v'] if r else 0) or 0
    except Exception:
        M['ar_overdue_n'], M['ar_overdue_v'] = 0, 0

    # 停滞机会点 / 超期线索
    d3 = (datetime.now() - timedelta(days=3)).strftime('%Y-%m-%d')
    M['leads_stale'] = cnt("SELECT COUNT(*) n FROM leads WHERE IFNULL(owner,'') IN (%s) "
                           "AND IFNULL(status,'') IN ('初次联系','持续跟进') "
                           "AND substr(IFNULL(created,''),1,10)<=?" % ph, (d3,))
    M['opps_idle'] = cnt("SELECT COUNT(*) n FROM opportunities WHERE IFNULL(owner,'') IN (%s) "
                         "AND IFNULL(ret,'')<>'1' AND substr(IFNULL(updated,''),1,10)<=?" % ph, (d3,))
    return M


def _wk_pct(a_, b_):
    try:
        b_ = float(b_ or 0)
        if b_ <= 0:
            return ''
        return '%.0f%%' % (float(a_ or 0) * 100.0 / b_)
    except Exception:
        return ''


WK_TAILS = [('tail1', '本周重点动作'), ('tail2', '下周计划'), ('tail3', '需负责人决策/协调')]


def _wk_ensure(c):
    c.execute("CREATE TABLE IF NOT EXISTS weekly_rep(id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "person TEXT, d0 TEXT, d1 TEXT, k TEXT, cur TEXT, rate TEXT, status TEXT, "
              "block TEXT, updated TEXT, updated_by TEXT, UNIQUE(person,d0,d1,k))")
    c.commit()


def _wk_saved(c, who, d0, d1):
    _wk_ensure(c)
    out = {}
    for r in c.execute("SELECT k,cur,rate,status,block,updated FROM weekly_rep "
                       "WHERE person=? AND d0=? AND d1=?", (who, d0, d1)):
        out[r['k']] = row2dict(r)
    return out


def _wk_targets(who):
    """从模板读目标/口径列，供页面显示（读不到就空）"""
    nm = WK_SHEET.get(who)
    if not nm or not WK_TPL:
        return {}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(WK_TPL)
        if nm not in wb.sheetnames:
            return {}
        ws = wb[nm]
        col, hdr = {}, 0
        for r in range(1, min(ws.max_row, 8) + 1):
            vals = [str(ws.cell(r, c_).value or '').strip() for c_ in range(1, ws.max_column + 1)]
            if '本周数据' in vals:
                hdr = r
                for idx, v in enumerate(vals, 1):
                    if v in ('指标', '工作/指标'):
                        col['ind'] = idx
                    elif v == '目标/口径':
                        col['tgt'] = idx
                    elif v == '序号':
                        col['no'] = idx
                break
        out = {}
        if hdr and col.get('tgt'):
            for r in range(hdr + 1, ws.max_row + 1):
                no = str(ws.cell(r, col.get('no', 1)).value or '').strip()
                t = str(ws.cell(r, col['tgt']).value or '').strip()
                if no.isdigit() and t:
                    out[no] = t
        wb.close()
        return out
    except Exception:
        return {}


def _wk_rows(who, M, P):
    """按模板行序生成 KPI（本行：序号/指标/本周/上周）；None = 系统算不出，留给本人手填"""
    R = []
    if who == '张茹滟':
        R = [
            (1, '有效询盘数', None, None),
            (2, '询盘24小时响应率', None, None),
            (3, '询盘转有效线索率', None, None),
            (4, '线索24h分发及登记完整率', None, None),
            (5, 'RFQ报价量（系统报价单数）', M['quotes_n'], P['quotes_n']),
            (6, 'RFQ 4小时首响率', None, None),
            (7, '公海获客数（本周入池未分配线索）', M['leads_sea'], P['leads_sea']),
            (8, '产品星级及信息完整率', None, None),
            (9, '有效关键词覆盖累计', None, None),
            (10, '周报/询盘台账及时率', None, None),
        ]
    elif who == '陈可雨':
        R = [
            (1, '腾道目标客户筛选数', None, None),
            (2, '目标客户背调完成率', None, None),
            (3, '背调线索入池数（24h率需手填）', M['leads_new'], P['leads_new']),
            (4, '客户信息画像完整率（必填项齐）', _wk_pct(M['cust_prof'], M['cust_new']),
             _wk_pct(P['cust_prof'], P['cust_new'])),
            (5, 'T10进口商线索汇总按时率', None, None),
            (6, '展会/展前邀约及现场有效接洽（展会线索数）', M['leads_show'], P['leads_show']),
            (7, '展会线索24小时入池（入池数）', M['leads_show'], P['leads_show']),
            (8, '主动询盘（客户主动询盘线索数）', M['leads_rfq'], P['leads_rfq']),
            (9, '重点客户维护触达（本周更新客户数）', M['cust_touch'], P['cust_touch']),
            (10, '复盘报告及周报按时率', None, None),
        ]
    elif who == '熊丽君':  # 负责人（June 口径）
        R = [
            (1, '新增线索/有效线索', '新增 %d 条、有效 %d 条' % (M['leads_new'], M['leads_valid']),
             '新增 %d 条、有效 %d 条' % (P['leads_new'], P['leads_valid'])),
            (2, '24小时入池率', None, None),
            (3, '本周定级 A/B/C 数', 'A %d / B %d / C %d' % (M['leads_A'], M['leads_B'], M['leads_C']),
             'A %d / B %d / C %d' % (P['leads_A'], P['leads_B'], P['leads_C'])),
            (4, '新增机会点数', '%d 个' % M['opps_new'], '%d 个' % P['opps_new']),
            (5, '机会点转签约率', _wk_pct(M['contracts_n'], M['opps_new']),
             _wk_pct(P['contracts_n'], P['opps_new'])),
            (6, 'RFQ报价量（均价审批时效）',
             '%d 单%s' % (M['quotes_n'], ('，平均审批 %.1f 小时' % M['quote_audit_h']) if M['quote_audit_h'] else ''),
             '%d 单%s' % (P['quotes_n'], ('，平均审批 %.1f 小时' % P['quote_audit_h']) if P['quote_audit_h'] else '')),
            (7, '本周签约额', _wk_money(M['contracts_amt'], 'CNY'), _wk_money(P['contracts_amt'], 'CNY')),
            (8, '本周回款额', _wk_money(M['pay_amt'], 'CNY'), _wk_money(P['pay_amt'], 'CNY')),
            (9, '逾期/高风险客户数', '%d 家（欠 %s）' % (M['ar_overdue_n'], _wk_money(M['ar_overdue_v'], 'CNY')),
             '%d 家' % P['ar_overdue_n']),
            (10, '需总经理决策事项', None, None),
        ]
    elif who not in WK_SHEET:
        def _dn(tbl, X):
            return len([d for d in X['docs'] if d['tbl'] == tbl])

        def _da(tbl, X):
            s = 0.0
            for d in X['docs']:
                if d['tbl'] == tbl and d['amount'] not in (None, ''):
                    try:
                        s += float(d['amount'] or 0)
                    except Exception:
                        pass
            return s

        if who == '高振永':          # 外贸技术支持
            R = [
                (1, '技术方案/图纸输出数', None, None),
                (2, '报价技术支撑（本周参与报价单数）', '%d 单' % _dn('quotes', M), '%d 单' % _dn('quotes', P)),
                (3, '客户技术答疑响应及时率', None, None),
                (4, '项目技术交底/评审（本周新建项目）', '%d 个' % _dn('projects', M), '%d 个' % _dn('projects', P)),
                (5, '生产技术支持（本周生产单数）', '%d 张' % _dn('production', M), '%d 张' % _dn('production', P)),
                (6, '生产异常处理及时率', None, None),
                (7, '采购技术规格确认（本周采购单数）', '%d 张' % _dn('purchases', M), '%d 张' % _dn('purchases', P)),
                (8, '选型/配置错误导致返工数（目标 0）', None, None),
                (9, '技术资料更新（型号/参数/图纸）', None, None),
                (10, '周报及技术文档归档及时率', None, None),
            ]
        elif who == '王嘉译':        # 新媒体运营 / 内容获客
            R = [
                (1, '内容产出数（视频/图文）', None, None),
                (2, '本周发布条数（全平台）', None, None),
                (3, '主页/店铺访问量', None, None),
                (4, '社媒询盘线索数（本周新增线索）', '%d 条' % M['leads_new'], '%d 条' % P['leads_new']),
                (5, '内容引流入池线索（未分配公海）', '%d 条' % M['leads_sea'], '%d 条' % P['leads_sea']),
                (6, '素材库新增（图片/视频/案例）', None, None),
                (7, 'GEO/独立站文章更新数', None, None),
                (8, '关键词覆盖/排名进展', None, None),
                (9, '询盘转有效线索率', None, None),
                (10, '周报及内容台账及时率', None, None),
            ]
        elif who == '李艳英':        # 采购
            R = [
                (1, '本周采购单数', '%d 张' % _dn('purchases', M), '%d 张' % _dn('purchases', P)),
                (2, '本周采购金额', _wk_money(_da('purchases', M), 'CNY'), _wk_money(_da('purchases', P), 'CNY')),
                (3, '到货及时率', None, None),
                (4, '本周入库单数', '%d 张' % _dn('inbounds', M), '%d 张' % _dn('inbounds', P)),
                (5, '询价比价（本周询价家数）', None, None),
                (6, '采购降本金额', None, None),
                (7, '新增/评估供应商数', None, None),
                (8, '缺料/断料次数（目标 0）', None, None),
                (9, '生产物料齐套率', None, None),
                (10, '周报及采购台账及时率', None, None),
            ]
        elif who == '夏丽珍':        # 财务
            R = [
                (1, '开票数/开票金额', None, None),
                (2, '本周回款单数', '%d 张' % _dn('payments', M), '%d 张' % _dn('payments', P)),
                (3, '本周回款金额', _wk_money(_da('payments', M), 'CNY'), _wk_money(_da('payments', P), 'CNY')),
                (4, '本周付款单数', '%d 张' % _dn('payments_out', M), '%d 张' % _dn('payments_out', P)),
                (5, '本周付款金额', _wk_money(_da('payments_out', M), 'CNY'), _wk_money(_da('payments_out', P), 'CNY')),
                (6, '逾期应收客户数（欠款额）', '%d 家（欠 %s）' % (M['ar_overdue_n'], _wk_money(M['ar_overdue_v'], 'CNY')),
                 '%d 家（欠 %s）' % (P['ar_overdue_n'], _wk_money(P['ar_overdue_v'], 'CNY'))),
                (7, '对账完成率', None, None),
                (8, '汇率/税务参数维护', None, None),
                (9, '单据审核时效（平均小时）',
                 ('%.1f 小时' % M['quote_audit_h']) if M['quote_audit_h'] else None,
                 ('%.1f 小时' % P['quote_audit_h']) if P['quote_audit_h'] else None),
                (10, '周报及财务报表及时率', None, None),
            ]
        elif who == '陈雨诗':        # 外贸行政人事
            R = [
                (1, '招聘：在招岗位数', None, None),
                (2, '面试安排/到面人数', None, None),
                (3, '入离职手续办理数', None, None),
                (4, '考勤异常处理数', None, None),
                (5, '培训组织（场次/学时）', None, None),
                (6, '合同及人事档案归档数', None, None),
                (7, '行政费用/办公用品单据处理', None, None),
                (8, '制度/通知发布数', None, None),
                (9, '系统操作日志核查条数', None, None),
                (10, '周报及行政台账及时率', None, None),
            ]
        else:
            R = [
                (1, '本周新增线索（有效）', '%d（%d）' % (M['leads_new'], M['leads_valid']),
                 '%d（%d）' % (P['leads_new'], P['leads_valid'])),
                (2, '本周跟进/推进线索', '%d 条' % M['leads_move'], '%d 条' % P['leads_move']),
                (3, '本周新增客户', '%d 家' % M['cust_new'], '%d 家' % P['cust_new']),
                (4, '本周新增机会点', '%d 个' % M['opps_new'], '%d 个' % P['opps_new']),
                (5, '本周经手单据', '%d 张' % M['docs_n'], '%d 张' % P['docs_n']),
                (6, '本周报价单', '%d 单' % M['quotes_n'], '%d 单' % P['quotes_n']),
                (7, '本周签约额', _wk_money(M['contracts_amt'], 'CNY'), _wk_money(P['contracts_amt'], 'CNY')),
                (8, '本周回款额', _wk_money(M['pay_amt'], 'CNY'), _wk_money(P['pay_amt'], 'CNY')),
                (9, '超期未跟进线索', '%d 条' % M['leads_stale'], '%d 条' % P['leads_stale']),
                (10, '停滞机会点', '%d 个' % M['opps_idle'], '%d 个' % P['opps_idle']),
            ]
    return R


def _wk_rowobj(r, sv, tg):
    no, ind, auto, prev = r[0], r[1], r[2], r[3]
    s = sv.get(str(no), {})
    cur = s.get('cur')
    if cur in (None, ''):
        cur = auto
    return {'no': no, 'ind': ind, 'auto': ('' if auto in (None, '') else str(auto)),
            'cur': ('' if cur in (None, '') else str(cur)), 'prev': ('' if prev in (None, '') else str(prev)),
            'rate': s.get('rate') or '', 'status': s.get('status') or '', 'block': s.get('block') or '',
            'target': tg.get(str(no), ''), 'fn': (cur != auto)}


def weekly_data(c, who, d0, d1):
    """一周数据（只读）：KPI 行 + 单据明细 + 文字稿"""
    p0, p1 = _wk_prev(d0, d1)
    M = _wk_metrics(c, who, d0, d1)
    P = _wk_metrics(c, who, p0, p1)
    rows = _wk_rows(who, M, P)
    _sv = _wk_saved(c, who, d0, d1)
    _tg = _wk_targets(who)
    rt = next((x for x in ROLES if x['uname'] == who), None) or {}
    D = {'person': who, 'd0': d0, 'd1': d1, 'p0': p0, 'p1': p1,
         'role': rt.get('role', ''), 'dept': rt.get('dept', ''),
         'rows': [_wk_rowobj(r, _sv, _tg) for r in rows],
         'tails': {k2: (_sv.get(k2, {}).get('cur') or '') for k2, _ in WK_TAILS},
         'docs': M['docs'], 'metrics': {k: v for k, v in M.items() if k != 'docs'},
         'has_tpl': (who in WK_SHEET and bool(WK_TPL))}

    L = []
    L.append('周报｜%s（%s · %s）' % (who, rt.get('role', ''), rt.get('dept', '')))
    L.append('统计区间：%s（%s）~ %s（%s）　对比周：%s ~ %s'
             % (d0, _wk_wd(d0), d1, _wk_wd(d1), p0, p1))
    L.append('')
    L.append('一、KPI 完成情况')
    for r in D['rows']:
        cu = '—（需手填）' if r['cur'] in (None, '') else str(r['cur'])
        pv = '' if r['prev'] in (None, '') else ('　上周 ' + str(r['prev']))
        ex = ''
        if r['rate']:
            ex += '　完成率 ' + str(r['rate'])
        if r['status']:
            ex += '　' + str(r['status'])
        L.append('　%d. %s：%s%s%s' % (r['no'], r['ind'], cu, pv, ex))
        if r['block']:
            L.append('　　　卡点/动作：' + str(r['block']))
    L.append('')
    L.append('二、本周新建单据（%d 张）' % len(D['docs']))
    if D['docs']:
        for i, d in enumerate(D['docs'], 1):
            amt = ('　' + _wk_money(d['amount'], d['cur'])) if d['amount'] not in (None, '') else ''
            L.append('　%d. [%s] %s%s%s' % (i, d['label'], d['no'], amt,
                                            ('　' + d['status']) if d['status'] else ''))
    else:
        L.append('　本周没有新建单据。')
    L.append('')
    L.append('三、待办与风险')
    L.append('　超期未跟进线索 %d 条；停滞机会点 %d 个；逾期未回款 %d 家（合计 %s）。'
             % (M['leads_stale'], M['opps_idle'], M['ar_overdue_n'], _wk_money(M['ar_overdue_v'], 'CNY')))
    for k2, label in WK_TAILS:
        v2 = D['tails'].get(k2) or ''
        L.append('')
        L.append('四、' + label if k2 == 'tail1' else label)
        L.append('　' + (v2 or '—（待填）'))
    D['text'] = '\n'.join(L)
    return D


def weekly_xlsx(who, d0, d1):
    """按模板生成该岗位的 xlsx；无专属模板的人生成干净通用表。只填能算的格。"""
    import openpyxl
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
    from io import BytesIO
    c = conn()
    try:
        D = weekly_data(c, who, d0, d1)
    finally:
        c.close()
    rows = D['rows']
    keep = WK_SHEET.get(who) if WK_TPL else None

    if keep:
        wb = openpyxl.load_workbook(WK_TPL)
        for nm in list(wb.sheetnames):
            if nm != keep:
                del wb[nm]
        ws = wb[keep]
        hdr = None
        for r in range(1, min(ws.max_row, 8) + 1):
            if any(str(ws.cell(r, c_).value or '') == '本周数据' for c_ in range(1, ws.max_column + 1)):
                hdr = r
                break
        hdr = hdr or 2
        col = {}
        for c_ in range(1, ws.max_column + 1):
            v = str(ws.cell(hdr, c_).value or '')
            _cm = {'本周数据': 'cur', '上周数据': 'prev', '序号': 'no', '指标': 'ind',
                   '工作/指标': 'ind', '完成率': 'rate', '状态': 'status', '卡点/动作': 'block'}
            if v in _cm:
                col[_cm[v]] = c_
        by_no = {str(r['no']): r for r in rows}
        by_name = {r['ind']: r for r in rows}
        for r in range(hdr + 1, ws.max_row + 1):
            no = str(ws.cell(r, col.get('no', 1)).value or '').strip()
            hit = by_no.get(no)
            if hit is None:
                nm = str(ws.cell(r, col.get('ind', 2)).value or '').strip()
                for k, v in by_name.items():
                    if nm and (k == nm or nm in k or k in nm):
                        hit = v
                        break
            if hit is None:
                continue
            if hit['cur'] not in (None, '') and col.get('cur'):
                ws.cell(r, col['cur']).value = hit['cur']
            if hit['prev'] not in (None, '') and col.get('prev'):
                ws.cell(r, col['prev']).value = hit['prev']
            if col.get('rate') and hit.get('rate'):
                ws.cell(r, col['rate']).value = hit['rate']
            if col.get('status') and hit.get('status'):
                ws.cell(r, col['status']).value = hit['status']
            if col.get('block') and hit.get('block'):
                ws.cell(r, col['block']).value = hit['block']
        # 尾部三段（本周重点 / 下周 / 需负责人）
        def _tail_key(t):
            t = t.strip()
            if t.startswith('本周'):
                return 'tail1'
            if t.startswith('下周'):
                return 'tail2'
            if t.startswith('需负责人'):
                return 'tail3'
            return ''
        _sum = ('本周新建单据 %d 张（%s）；新增线索 %d 条、客户 %d 家、机会点 %d 个。'
                % (D['metrics']['docs_n'],
                   '、'.join(['%s %s' % (x['label'], x['no']) for x in D['docs'][:5]]) or '无',
                   D['metrics']['leads_new'], D['metrics']['cust_new'], D['metrics']['opps_new']))
        _conc = ('本周新增线索 %d 条、有效 %d 条；新增机会点 %d 个；新建单据 %d 张；逾期客户 %d 家。'
                 % (D['metrics']['leads_new'], D['metrics']['leads_valid'],
                    D['metrics']['opps_new'], D['metrics']['docs_n'], D['metrics']['ar_overdue_n']))
        for r in range(hdr + 1, ws.max_row + 1):
            v = str(ws.cell(r, 1).value or '')
            if '：' not in v:
                continue
            k = _tail_key(v.split('：')[0])
            if not k:
                continue
            man = (D['tails'].get(k) or '').strip()
            head = v.split('：')[0].strip()
            body = man if man else (_conc if (k == 'tail1' and '核心结论' in head) else (_sum if k == 'tail1' else ''))
            ws.cell(r, 1).value = head + '：\n' + body if body else head + '：'
    else:
        # 无专属模板：按岗位定制指标，自建干净表（不动公司模板）
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = who
        thin = Side(style='thin', color='B7C6CF')
        bd = Border(left=thin, right=thin, top=thin, bottom=thin)
        heads = ['序号', '指标', '本周数据', '上周数据', '完成率', '状态', '卡点/动作']
        ncol = len(heads)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
        t = ws['A1']
        t.value = '%s 周报　%s ~ %s' % (who, d0, d1)
        t.font = Font(name='微软雅黑', size=13, bold=True, color='1B3A4B')
        t.alignment = Alignment(horizontal='center', vertical='center')
        ws.row_dimensions[1].height = 30
        for i, h in enumerate(heads, 1):
            cc = ws.cell(2, i)
            cc.value = h
            cc.font = Font(name='微软雅黑', size=10.5, bold=True, color='1B3A4B')
            cc.fill = PatternFill('solid', fgColor='EAF2F6')
            cc.alignment = Alignment(horizontal='center', vertical='center')
            cc.border = bd
        ws.row_dimensions[2].height = 24
        keys = ['no', 'ind', 'cur', 'prev', 'rate', 'status', 'block']
        for i, r in enumerate(rows, 3):
            for j, k in enumerate(keys, 1):
                cc = ws.cell(i, j)
                cc.value = r.get(k) or ''
                cc.font = Font(name='微软雅黑', size=10)
                cc.alignment = Alignment(horizontal=('center' if j in (1,) else 'left'),
                                         vertical='center', wrap_text=True)
                cc.border = bd
            ws.row_dimensions[i].height = 24
        for col_, wd in zip('ABCDEFG', (6, 30, 16, 16, 10, 10, 30)):
            ws.column_dimensions[col_].width = wd
        n = 3 + len(rows) + 1
        tails = D['tails']
        auto1 = ('本周新建单据 %d 张（%s）；新增线索 %d 条、客户 %d 家、机会点 %d 个。'
                 % (D['metrics']['docs_n'],
                    '、'.join(['%s %s' % (x['label'], x['no']) for x in D['docs'][:5]]) or '无',
                    D['metrics']['leads_new'], D['metrics']['cust_new'], D['metrics']['opps_new']))
        for label, key, auto in (('本周重点动作', 'tail1', auto1),
                                 ('下周计划', 'tail2', ''),
                                 ('需负责人决策/协调', 'tail3', '')):
            cc = ws.cell(n, 1)
            cc.value = label + '：'
            cc.font = Font(name='微软雅黑', size=10.5, bold=True, color='1B3A4B')
            n += 1
            body = (tails.get(key) or '').strip() or auto
            if body:
                ws.merge_cells(start_row=n, start_column=1, end_row=n, end_column=ncol)
                bc = ws.cell(n, 1)
                bc.value = body
                bc.font = Font(name='微软雅黑', size=10)
                bc.alignment = Alignment(vertical='center', wrap_text=True)
                ws.row_dimensions[n].height = max(22, 18 * (1 + len(body) // 60))
                n += 1
            n += 0
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue(), '外贸部周报_%s_%s_%s.xlsx' % (who, d0.replace('-', ''), d1.replace('-', ''))


def build_dash(user):
    c = conn()
    try:
        return _build_dash(c, user)
    finally:
        c.close()


def _build_dash(c, user):
    r = next((x for x in ROLES if x['uname'] == user), None) or ROLES[0]
    role, dept = r['role'], r['dept']
    td = today()
    hh = datetime.now().hour
    gw = '上午好' if hh < 12 else ('下午好' if hh < 18 else '晚上好')
    D = {'user': user, 'role': role, 'dept': dept, 'today': td,
         'greet': gw + '，' + user, 'kpis': [], 'panels': [], 'overview': None}

    # ---------- 张伟 · 总经理 ----------
    if user == '张伟':
        ct = _n(_rows(c, "SELECT SUM(amount) v FROM contracts WHERE status='执行中'")[0]['v'])
        pd = _n(_rows(c, "SELECT SUM(amount) v FROM payments WHERE status IN ('部分回款','已结清')")[0]['v'])
        cs = _rows(c, "SELECT id FROM contracts WHERE status='执行中'")
        pj = _rows(c, "SELECT * FROM projects")
        D['kpis'] = [
            _kpi('合同总额', _usd(ct), '%d 份生效合同' % len(cs), 'g'),
            _kpi('累计回款', _usd(pd), '回款率 %.1f%%' % ((pd / ct * 100) if ct else 0), 'b'),
            _kpi('应收余额', _usd(ct - pd), '合同额 − 已回款', 'r'),
            _kpi('项目总数', len(pj), '在建 %d 个' % len([x for x in pj if x.get('sign_date')]), ''),
        ]
        rev = _rows(c, """SELECT v.review_no,v.step,v.opp_id,o.title,o.amount,o.currency
            FROM reviews v LEFT JOIN opportunities o ON o.id=v.opp_id
            WHERE v.result IS NULL OR v.result='' ORDER BY v.id""")
        D['panels'].append(_panel('待我评审', ['评审单号', '环节', '机会点', '金额'],
            [[x['review_no'], x['step'], x['title'] or ('#' + str(x['opp_id'])), _usd(x['amount'], x['currency'])] for x in rev],
            'reviews', '没有待评审的机会点'))
        od = _rows(c, """SELECT p.pay_no,p.invoice_no,p.amount,p.currency,p.due_date,p.status,c.name_en
            FROM payments p LEFT JOIN customers c ON c.id=p.customer_id
            WHERE p.due_date IS NOT NULL AND p.due_date<>'' AND p.due_date < ?
            AND p.status <> '已结清' ORDER BY p.due_date""", (td,))
        D['panels'].append(_panel('逾期未回款', ['回款单', '客户', '金额', '到期日', '逾期'],
            [[x['pay_no'], x['name_en'] or '—', _usd(x['amount'], x['currency']), x['due_date'],
              ('%d 天' % _od(x['due_date'])) if _od(x['due_date']) is not None else '—'] for x in od],
            'payments', '没有逾期账款'))
        pl = _rows(c, "SELECT proj_no,title,amount,currency,owner FROM projects ORDER BY id DESC LIMIT 8")
        D['panels'].append(_panel('在建项目', ['项目编号', '项目名称', '金额', '负责人'],
            [[x['proj_no'], x['title'], _usd(x['amount'], x['currency']), x['owner'] or '—'] for x in pl],
            'projects', '还没有项目'))

        D['overview'] = _overview(c)

    # ---------- 熊丽君 · 国贸部负责人 ----------
    elif user == '熊丽君':
        lt = _rows(c, "SELECT COUNT(*) n FROM leads")[0]['n']
        la = _rows(c, "SELECT COUNT(*) n FROM leads WHERE grade LIKE 'A%'")[0]['n']
        oa = _n(_rows(c, "SELECT SUM(amount) v FROM opportunities")[0]['v'])
        on = _rows(c, "SELECT COUNT(*) n FROM opportunities")[0]['n']
        rv = _rows(c, "SELECT COUNT(*) n FROM reviews WHERE result IS NULL OR result=''")[0]['n']
        D['kpis'] = [
            _kpi('线索池总量', lt, 'A 类高意向 %d 条' % la, 'b'),
            _kpi('A 类线索', la, '优先跟进', 'g'),
            _kpi('机会池金额', _usd(oa), '%d 个机会点' % on, ''),
            _kpi('待确认评审', rv, '需要我过' if rv else '已清', 'a' if rv else 'g'),
        ]
        fo = _rows(c, """SELECT company,grade,next_follow,owner,country FROM leads
            WHERE next_follow IS NOT NULL AND next_follow<>'' ORDER BY next_follow""")
        D['panels'].append(_panel('团队待跟进', ['客户', '等级', '提醒日', '归属', '国家'],
            [[x['company'], (x['grade'] or '')[:1], x['next_follow'], x['owner'] or '—', x['country'] or '—'] for x in fo],
            'leads', '没有安排跟进'))
        op = _rows(c, "SELECT opp_no,title,amount,currency,prob,owner FROM opportunities ORDER BY amount DESC")
        D['panels'].append(_panel('机会池', ['机会点', '名称', '金额', '概率', '负责人'],
            [[x['opp_no'], x['title'], _usd(x['amount'], x['currency']), str(x['prob'] or '') + '%', x['owner'] or '—'] for x in op],
            'opps', '机会池是空的'))

        D['overview'] = _overview(c)

    # ---------- 高振永 · 外贸技术支持 ----------
    elif user == '高振永':
        pr = _rows(c, "SELECT * FROM production")
        wip = len([x for x in pr if (x.get('status') or '') == '生产中'])
        done = len([x for x in pr if (x.get('status') or '') in ('已入库', '已完工')])
        pu = _rows(c, "SELECT * FROM purchases")
        way = len([x for x in pu if (x.get('status') or '') == '在途'])
        D['kpis'] = [
            _kpi('在制订单', wip, '生产线上', 'b'),
            _kpi('已完工', done, '可发运', 'g'),
            _kpi('采购在途', way, '等供应商交货', ''),
            _kpi('生产单总数', len(pr), '含已入库', 'a'),
        ]
        D['panels'].append(_panel('生产订单', ['生产单号', '产品', '数量', '进度', '计划完工', '状态'],
            [[x['prod_no'], x['product'], '%s %s' % (x['qty'], x.get('unit') or '面'), str(x['progress'] or 0) + '%',
              x['plan_end'] or '—', x['status']] for x in pr], 'production', '还没有生产订单'))
        D['panels'].append(_panel('采购单', ['采购单号', '物料', '数量', '供应商', '下单日', '状态'],
            [[x['po_no'], x['material'], x['qty'], x['supplier'] or '—', x['odate'] or '—', x['status']] for x in pu],
            'purchases', '还没有采购单'))

        D['overview'] = _overview(c)

    # ---------- 王嘉译 · 新媒体运营·AI中心 ----------
    elif user == '王嘉译':
        ls = _rows(c, "SELECT * FROM leads WHERE source='新媒体推广' OR owner=?", (user,))
        a = len([x for x in ls if (x.get('grade') or '').startswith('A')])
        cnv = len([x for x in ls if (x.get('status') or '') == '转机会点'])
        op = _rows(c, "SELECT COUNT(*) n FROM opportunities WHERE owner=?", (user,))[0]['n']
        D['kpis'] = [
            _kpi('新媒体线索', len(ls), '来自新媒体推广', 'b'),
            _kpi('A 类高意向', a, '优先跟', 'g'),
            _kpi('已转机会', cnv, '转化率 %.0f%%' % ((cnv / len(ls) * 100) if ls else 0), ''),
            _kpi('我的机会点', op, '名下机会单', 'a'),
        ]
        D['panels'].append(_panel('新媒体来源线索', ['线索编号', '客户', '等级', '状态', '归属', '提醒日'],
            [[x['lead_no'], x['company'], (x['grade'] or '')[:1], x['status'], x['owner'] or '—', x['next_follow'] or '—'] for x in ls],
            'leads', '新媒体还没有带来线索'))

    # ---------- 陈可雨 · 外贸助理 ----------
    elif user == '陈可雨':
        my = _rows(c, "SELECT * FROM leads WHERE owner=?", (user,))
        todo = [x for x in my if (x.get('next_follow') or '') and x['next_follow'] <= td
                and (x.get('status') or '') not in ('无效关闭', '转机会点', '暂时搁置')]
        qs = _rows(c, "SELECT * FROM quotes WHERE customer_id IN (SELECT id FROM customers WHERE owner=?)", (user,))
        cs = _rows(c, "SELECT * FROM contracts WHERE customer_id IN (SELECT id FROM customers WHERE owner=?)", (user,))
        pj = _rows(c, "SELECT * FROM projects WHERE owner=?", (user,))
        D['kpis'] = [
            _kpi('我的线索', len(my), '名下线索', 'b'),
            _kpi('今日待跟进', len(todo), '不能拖' if todo else '清空了', 'r' if todo else 'g'),
            _kpi('我的报价', len(qs), '共 %d 份' % len(qs), ''),
            _kpi('我的合同', len(cs), '已签约', 'a'),
        ]
        D['panels'].append(_panel('今日待跟进', ['客户', '等级', '来源', '状态', '国家'],
            [[x['company'], (x['grade'] or '')[:1], x['source'] or '—', x['status'], x['country'] or '—'] for x in todo],
            'leads', '今天没有要跟进的，可以去线索池捞新的'))
        D['panels'].append(_panel('我的项目', ['项目编号', '项目名称', '金额', '签约日'],
            [[x['proj_no'], x['title'], _usd(x['amount'], x['currency']), x['sign_date'] or '—'] for x in pj],
            'projects', '名下还没有项目'))

    # ---------- 陈雨诗 · 外贸行政人事 ----------
    elif user == '陈雨诗':
        lg = _rows(c, "SELECT * FROM logs ORDER BY id DESC LIMIT 12")
        tot = _rows(c, "SELECT COUNT(*) n FROM logs")[0]['n']
        act = len(set([x.get('user') for x in _rows(c, "SELECT user FROM logs WHERE ts LIKE ?", (td + '%',))]))
        D['kpis'] = [
            _kpi('操作记录', tot, '全部日志', 'b'),
            _kpi('系统账号', len(ROLES), '10 个岗位', ''),
            _kpi('今日活跃', act, '有人操作' if act else '还没人', 'g'),
            _kpi('异常操作', 0, '暂无', 'g'),
        ]
        D['panels'].append(_panel('最近操作', ['时间', '操作人', '动作', '内容'],
            [[x.get('ts') or '', x.get('user') or '', x.get('action') or '',
              x.get('detail') or x.get('target') or ''] for x in lg], 'logs', '还没有操作记录'))

    # ---------- 张茹滟 · 中国制造网平台运营 ----------
    elif user == '张茹滟':
        ls = _rows(c, "SELECT * FROM leads WHERE source='中国制造网'")
        a = len([x for x in ls if (x.get('grade') or '').startswith('A')])
        cnv = len([x for x in ls if (x.get('status') or '') == '转机会点'])
        todo = len([x for x in ls if (x.get('next_follow') or '') and x['next_follow'] <= td])
        D['kpis'] = [
            _kpi('平台询盘', len(ls), '中国制造网来源', 'b'),
            _kpi('A 类高意向', a, '优先跟', 'g'),
            _kpi('已转机会', cnv, '转化率 %.0f%%' % ((cnv / len(ls) * 100) if ls else 0), ''),
            _kpi('待跟进', todo, '今天该联系' if todo else '清空了', 'r' if todo else 'g'),
        ]
        D['panels'].append(_panel('平台来源线索', ['线索编号', '客户', '国家', '等级', '状态', '归属', '提醒日'],
            [[x['lead_no'], x['company'], x['country'] or '—', (x['grade'] or '')[:1], x['status'],
              x['owner'] or '—', x['next_follow'] or '—'] for x in ls], 'leads', '平台还没有询盘'))

    # ---------- 崔永越 · 外贸业务员 ----------
    elif user == '崔永越':
        my = _rows(c, "SELECT * FROM leads WHERE owner=?", (user,))
        op = _rows(c, "SELECT * FROM opportunities WHERE owner=?", (user,))
        qs = _rows(c, "SELECT * FROM quotes WHERE customer_id IN (SELECT id FROM customers WHERE owner=?)", (user,))
        cs = _rows(c, "SELECT * FROM contracts WHERE customer_id IN (SELECT id FROM customers WHERE owner=?)", (user,))
        todo = [x for x in my if (x.get('next_follow') or '') and x['next_follow'] <= td
                and (x.get('status') or '') not in ('无效关闭', '转机会点', '暂时搁置')]
        D['kpis'] = [
            _kpi('我的线索', len(my), '名下线索', 'b'),
            _kpi('今日待跟进', len(todo), '不能拖' if todo else '清空了', 'r' if todo else 'g'),
            _kpi('我的报价额', _usd(_n(sum([_n(x['amount']) for x in qs]))), '%d 份报价' % len(qs), ''),
            _kpi('我的合同额', _usd(_n(sum([_n(x['amount']) for x in cs]))), '%d 份合同' % len(cs), 'a'),
        ]
        D['panels'].append(_panel('今日待跟进', ['客户', '等级', '来源', '状态', '国家'],
            [[x['company'], (x['grade'] or '')[:1], x['source'] or '—', x['status'], x['country'] or '—'] for x in todo],
            'leads', '今天没有待跟进 —— 去线索池接一条新线索'))
        D['panels'].append(_panel('我的机会点', ['机会点', '名称', '金额', '概率'],
            [[x['opp_no'], x['title'], _usd(x['amount'], x['currency']), str(x['prob'] or '') + '%'] for x in op],
            'opps', '名下还没有机会点'))

    # ---------- 李艳英 · 采购 ----------
    elif user == '李艳英':
        pu = _rows(c, "SELECT * FROM purchases")
        wait = len([x for x in pu if (x.get('status') or '') not in ('在途', '已入库')])
        way = len([x for x in pu if (x.get('status') or '') == '在途'])
        arv = len([x for x in pu if (x.get('status') or '') == '已入库'])
        pr = _rows(c, "SELECT * FROM production WHERE status='生产中'")
        D['kpis'] = [
            _kpi('待采购', wait, '还没下单' if wait else '无', 'r' if wait else 'g'),
            _kpi('在途采购', way, '等供应商交货', 'b'),
            _kpi('已入库', arv, '本月到货', 'g'),
            _kpi('生产中订单', len(pr), '要盯物料', ''),
        ]
        D['panels'].append(_panel('采购单', ['采购单号', '物料', '数量', '供应商', '下单日', '状态'],
            [[x['po_no'], x['material'], x['qty'], x['supplier'] or '—', x['odate'] or '—', x['status']] for x in pu],
            'purchases', '没有采购单'))
        D['panels'].append(_panel('生产中 · 物料要盯', ['生产单号', '产品', '数量', '进度', '完工日'],
            [[x['prod_no'], x['product'], x['qty'], str(x['progress'] or 0) + '%', x['plan_end'] or '—'] for x in pr],
            'production', '没有在制订单'))

    # ---------- 夏丽珍 · 财务 ----------
    elif user == '夏丽珍':
        # ============ 财务工作台（2026-12-01 需求 #16）============
        pairs = latest_rates(c)

        def to_cny(x, cur):
            try:
                rt, _u, _i2 = rate_to_cny(cur or 'CNY', pairs)
                return float(x or 0) * (rt if rt else 1.0)
            except Exception:
                return float(x or 0)

        def rmb(x):
            try:
                return '\u00a5%s' % format(int(round(float(x or 0))), ',d')
            except Exception:
                return '\u00a50'

        def amt(a0, cur):
            try:
                v = float(a0 or 0)
            except Exception:
                v = 0.0
            cur = (cur or 'USD').upper()
            sym = {'USD': '$', 'CNY': '\u00a5', 'EUR': '\u20ac'}.get(cur, '')
            if cur in ('UZS', 'KZT'):
                return sym + format(int(round(v)), ',d') + ' ' + cur
            return sym + format(v, ',.2f')

        _cus = {}
        for _x in _rows(c, "SELECT id, name_en FROM customers"):
            _cus[int(_x['id'])] = _x['name_en'] or ''
        _pno = {}
        for _x in _rows(c, "SELECT id, proj_no FROM projects"):
            _pno[int(_x['id'])] = _x['proj_no'] or ''

        # ---------- 应收（按项目：合同含税 − 已回款） ----------
        recv_rows = []
        recv_tot = recv_unpaid = recv_over = 0.0
        recv_over_n = 0
        for _x in _rows(c, "SELECT id, proj_no, customer_id FROM projects"):
            pid = int(_x['id'])
            fr = proj_receive(c, pid)
            if _c2(fr['total']) <= 0 or _c2(fr['unpaid']) <= 0:
                continue
            _c0 = c.execute("SELECT currency, pay_due FROM contracts WHERE proj_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
            cur = ((_c0['currency'] if _c0 else '') or 'USD')
            due = ((_c0['pay_due'] if _c0 else '') or '')
            late = _od(due) if due else None
            over = (late is not None and late > 0 and _c2(fr['unpaid']) > 0)
            recv_tot += to_cny(fr['total'], cur)
            recv_unpaid += to_cny(fr['unpaid'], cur)
            if over:
                recv_over += to_cny(fr['unpaid'], cur)
                recv_over_n += 1
            if over:
                st = '\u903e\u671f %d \u5929' % late
            elif _c2(fr['unpaid']) <= 0:
                st = '\u5df2\u6536\u6e05'
            else:
                st = '\u6b63\u5e38'
            recv_rows.append({
                'k': (-(late or 0) if over else -9999),
                'row': [_x['proj_no'] or ('#' + str(pid)),
                        _cus.get(int(_x['customer_id'] or 0), '') or '\u2014',
                        amt(fr['total'], cur),
                        ('%.2f%%' % fr['tax_rate']) if fr['tax_rate'] else '\u2014',
                        due or '\u2014',
                        amt(fr['unpaid'], cur),
                        st],
            })
        recv_rows.sort(key=lambda z: z['k'])

        # ---------- 应付（按采购单：含税额 − 已付款） ----------
        pay_rows = []
        pay_tot = pay_unpaid = pay_over = 0.0
        pay_over_n = 0
        for _x in _rows(c, "SELECT * FROM purchases"):
            rid = int(_x['id'])
            f = po_finance(c, rid)
            if not f or _c2(f['total']) <= 0 or _c2(f['unpaid']) <= 0:
                continue
            due = (_x.get('pay_due') or '')
            late = _od(due) if due else None
            over = (late is not None and late > 0 and _c2(f['unpaid']) > 0)
            cur = (_x.get('currency') or 'CNY')
            pay_tot += to_cny(f['total'], cur)
            pay_unpaid += to_cny(f['unpaid'], cur)
            if over:
                pay_over += to_cny(f['unpaid'], cur)
                pay_over_n += 1
            _cd = _x.get('credit_days')
            term = ''
            try:
                if _cd not in (None, ''):
                    term = '%d \u5929 \u00b7 ' % int(float(_cd))
            except Exception:
                term = ''
            pay_rows.append({
                'k': (-(late or 0) if over else -9999),
                'row': [_x.get('po_no') or ('#' + str(rid)),
                        _x.get('supplier') or '\u2014',
                        amt(f['total'], cur),
                        ('%.2f%%' % f['tax_rate']) if f['tax_rate'] else '\u2014',
                        term + (due or '\u2014'),
                        amt(f['unpaid'], cur),
                        f['status']],
            })
        pay_rows.sort(key=lambda z: z['k'])

        D['kpis'] = [
            _kpi('\u5408\u540c\u603b\u989d\uff08\u542b\u7a0e\uff09', rmb(recv_tot), '\u6298\u4eba\u6c11\u5e01\u5408\u8ba1', 'g'),
            _kpi('\u5e94\u6536\u672a\u6536', rmb(recv_unpaid), '\u5408\u540c\u542b\u7a0e\u989d \u2212 \u5df2\u56de\u6b3e', 'b'),
            _kpi('\u5e94\u4ed8\u672a\u4ed8', rmb(pay_unpaid), '\u91c7\u8d2d\u542b\u7a0e\u989d \u2212 \u5df2\u4ed8\u6b3e', 'r' if _c2(pay_unpaid) > 0 else 'g'),
            _kpi('\u903e\u671f\u5408\u8ba1', rmb(recv_over + pay_over),
                 '\u5e94\u6536 %d \u7b14 / \u5e94\u4ed8 %d \u7b14' % (recv_over_n, pay_over_n),
                 'r' if (recv_over_n + pay_over_n) else 'g'),
        ]

        D['panels'].append(_panel('\u5f85\u6536\u6b3e \u00b7 \u6309\u9879\u76ee',
            ['\u9879\u76ee\u53f7', '\u5ba2\u6237', '\u5408\u540c\u542b\u7a0e\u989d', '\u7a0e\u7387', '\u5230\u671f\u65e5', '\u5f85\u6536', '\u72b6\u6001'],
            [z['row'] for z in recv_rows][:30], 'contracts', '\u6ca1\u6709\u5f85\u6536\u6b3e\u9879\u76ee'))
        D['panels'].append(_panel('\u5f85\u4ed8\u6b3e \u00b7 \u6309\u91c7\u8d2d\u5355',
            ['\u91c7\u8d2d\u5355', '\u4f9b\u5e94\u5546', '\u542b\u7a0e\u989d', '\u7a0e\u7387', '\u8d26\u671f / \u5230\u671f', '\u5f85\u4ed8', '\u72b6\u6001'],
            [z['row'] for z in pay_rows][:30], 'purchases', '\u6ca1\u6709\u5f85\u4ed8\u6b3e\u91c7\u8d2d\u5355'))

        # ---------- 生产订单 ----------
        _prrow = []
        for _x in _rows(c, "SELECT * FROM production ORDER BY id DESC"):
            fu = (_x.get('follow_up') or '')
            ph = (_x.get('follow_phone') or '')
            who = (fu + (' ' + ph if ph else '')) if fu else (ph or '\u2014')
            dd = (_x.get('due_date') or '')
            late = _od(dd) if dd else None
            _prrow.append([_x.get('prod_no') or '',
                           _pno.get(int(_x.get('proj_id') or 0), '') or '\u2014',
                           _x.get('product') or '\u2014',
                           str(_x.get('progress') or 0) + '%',
                           (dd or '\u2014') + (('\uff08\u903e\u671f %d \u5929\uff09' % late) if (late is not None and late > 0) else ''),
                           _x.get('vendor') or '\u2014',
                           who,
                           _x.get('status') or '\u2014'])
        D['panels'].append(_panel('\u751f\u4ea7\u8ba2\u5355 \u00b7 \u5168\u91cf',
            ['\u751f\u4ea7\u5355\u53f7', '\u9879\u76ee', '\u4ea7\u54c1', '\u8fdb\u5ea6', '\u4ea4\u671f', '\u751f\u4ea7\u5355\u4f4d', '\u8ddf\u8e2a\u4eba', '\u72b6\u6001'],
            _prrow[:30], 'production', '\u8fd8\u6ca1\u6709\u751f\u4ea7\u8ba2\u5355'))

        # ---------- 付款单待核实 ----------
        _po = _rows(c, "SELECT * FROM payments_out ORDER BY id DESC")
        _porow = []
        for _x in _po:
            if (_x.get('status') or '') == '\u5df2\u786e\u8ba4':
                continue
            _porow.append([_x.get('pay_no') or '',
                           _pno.get(int(_x.get('po_id') or 0), '') or ('#' + str(_x.get('po_id') or '')),
                           amt(_x.get('amount'), _x.get('currency')),
                           _x.get('pdate') or '\u2014',
                           _x.get('method') or '\u2014',
                           _x.get('status') or '\u2014'])
        D['panels'].append(_panel('\u4ed8\u6b3e\u5355 \u00b7 \u5f85\u8d22\u52a1\u6838\u5b9e',
            ['\u4ed8\u6b3e\u5355', '\u91c7\u8d2d\u5355', '\u91d1\u989d', '\u4ed8\u6b3e\u65e5', '\u65b9\u5f0f', '\u72b6\u6001'],
            _porow[:30], 'payments_out', '\u6ca1\u6709\u5f85\u6838\u5b9e\u7684\u4ed8\u6b3e\u5355'))

    # ---------- 兜底 ----------
    else:
        D['kpis'] = [_kpi('线索池总量', _rows(c, "SELECT COUNT(*) n FROM leads")[0]['n'], '全部', 'b')]
        D['panels'].append(_panel('提示', ['说明'], [['该岗位还没有定制工作台']], '', ''))

    return D

def main():
    init()
    port = PORT0
    srv = None
    for i in range(20):
        try:
            srv = ThreadingHTTPServer(('0.0.0.0', port), H)
            break
        except OSError:
            port += 1
    if srv is None:
        print('no free port'); sys.exit(1)
    url = 'http://127.0.0.1:%d/' % port
    try:
        _hn = socket.gethostname()
        _lan = ''
        for _i in socket.getaddrinfo(_hn, None):
            _a = _i[4][0]
            if _a.count('.') == 3 and not _a.startswith('127.'):
                _lan = _a
                break
    except Exception:
        _lan = ''
    print('=' * 60)
    print(' 休元外贸 LTC 系统已启动')
    print('  本机访问: ' + url)
    if _lan:
        print('  同事访问: http://%s:%d/' % (_lan, port))
    print('  数据文件: ' + DB)
    print(' 数据文件: ' + DB)
    print('=' * 56)
    def openit():
        if os.name != 'nt' and not os.environ.get('DISPLAY'):
            return          # Linux 服务器无桌面，不弹浏览器
        time.sleep(1.0)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=openit, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
