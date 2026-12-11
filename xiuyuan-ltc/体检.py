# -*- coding: utf-8 -*-
"""休元外贸 LTC 换机体检（双击 体检.bat 即可）
逐项确认：依赖 / 文件 / 服务 / 每人登录 / 周报读取 / 周报导出
"""
import os, sys, json, sqlite3, socket, urllib.request, urllib.error, datetime
from urllib.parse import quote

os.environ['NO_PROXY'] = '127.0.0.1,localhost'
HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get('LTC_PORT') or 8911)
B = 'http://127.0.0.1:%d' % PORT
ok_n = bad_n = 0


def say(tag, msg):
    global ok_n, bad_n
    if tag == 'OK':
        ok_n += 1
        print('  [OK]   ' + msg)
    elif tag == 'NG':
        bad_n += 1
        print('  [NG]   ' + msg)
    else:
        print('         ' + msg)


def api(p, b=None, tk=None):
    h = {'Content-Type': 'application/json'}
    if tk:
        h['X-Token'] = tk
    r = urllib.request.Request(B + p, data=(json.dumps(b).encode() if b is not None else None),
                              headers=h, method=('POST' if b is not None else 'GET'))
    try:
        res = urllib.request.urlopen(r, timeout=40)
        return res.status, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, repr(e).encode()


print('=' * 58)
print(' 休元外贸 LTC 系统 · 换机体检')
print(' 目录：%s' % HERE)
print('=' * 58)

print('\n一、运行环境')
say('OK' if sys.version_info >= (3, 8) else 'NG', 'Python %s' % sys.version.split()[0])
say('--', '解释器路径：%s' % sys.executable)
_now = datetime.datetime.now().astimezone()
_oktz = _now.utcoffset() == datetime.timedelta(hours=8)
say('OK' if _oktz else 'NG',
    '系统时间 %s（%s）%s' % (_now.strftime('%Y-%m-%d %H:%M:%S'), _now.strftime('%z'),
                        '' if _oktz else '  ← 不是北京时间，系统里记录的时间会差 8 小时'))
try:
    import openpyxl
    say('OK', 'openpyxl %s（周报导出用）' % openpyxl.__version__)
except Exception:
    say('NG', '缺 openpyxl —— 周报导出会失败。命令：pip install openpyxl')

try:
    import rapidocr_onnxruntime  # noqa: F401
    say('OK', 'OCR 引擎已装（图片 / 扫描件可识别）')
    try:
        import ltc_parse
        say('OK' if ltc_parse.ocr_engine_ok() else 'NG',
            'OCR 引擎可用性自测：%s' % ('可用' if ltc_parse.ocr_engine_ok() else '不可用'))
    except Exception as _e:
        say('NG', 'ltc_parse 导入失败：%s' % _e)
except Exception:
    say('NG', '缺 OCR 引擎 —— 客户资料图片无法识别。命令：pip install -r requirements.txt')

print('\n二、关键文件')
for f, must in (('ltc_app.py', 1), ('ltc_ui.html', 1), ('ltc.db', 1),
                ('外贸部周报_模板.xlsx', 0), ('ltc_server.py', 1)):
    p = os.path.join(HERE, f)
    if os.path.exists(p):
        say('OK', '%-22s %8d B' % (f, os.path.getsize(p)))
    else:
        say('NG' if must else '--', '%-22s 缺少%s' % (f, '' if must else '（周报会退化为自建表）'))

print('\n三、服务是否在跑')
st, body = api('/api/rev')
if st == 200:
    say('OK', '/api/rev 正常，rev=%s' % json.loads(body.decode()).get('rev'))
elif st == 401:
    say('OK', '端口 %d 有响应（401=要登录，正常）' % PORT)
else:
    say('NG', '连不上 127.0.0.1:%d —— 先双击「启动外贸系统.bat」%s' % (PORT, body[:80]))
    print('\n结论：服务没起，后面的项跳过。')
    if sys.stdin and sys.stdin.isatty():
        input('\n回车关闭…')
    sys.exit(0)

print('\n四、逐人登录 + 周报读取 + 导出')
try:
    c = sqlite3.connect(os.path.join(HERE, 'ltc.db'))
    c.row_factory = sqlite3.Row
    users = [r['uname'] for r in c.execute('SELECT uname,pwd_hash FROM users ORDER BY id')]
    haspwd = {r['uname']: bool(r['pwd_hash']) for r in c.execute('SELECT uname,pwd_hash FROM users')}
    c.close()
except Exception as e:
    say('NG', '读不到 ltc.db：%s' % e)
    users, haspwd = [], {}

for u in users:
    if haspwd.get(u):
        say('--', '%-4s 有密码，跳过（本人登录即可正常用）' % u)
        continue
    st, body = api('/api/login', {'uname': u, 'pwd': ''})
    if st != 200:
        say('NG', '%-4s 登录失败 %s %s' % (u, st, body[:60]))
        continue
    tk = json.loads(body.decode()).get('token')
    st2, b2 = api('/api/weekly?u=' + quote(u), None, tk)
    try:
        nrow = len(json.loads(b2.decode()).get('rows') or [])
    except Exception:
        nrow = -1
    st3, b3 = api('/api/weekly_export', None, tk)
    good = (st2 == 200 and nrow == 10 and st3 == 200 and b3[:2] == b'PK' and len(b3) > 3000)
    say('OK' if good else 'NG', '%-4s 登录✓ 周报 %d 行 导出 %d B' % (u, nrow, len(b3)))

print('\n' + '=' * 58)
print(' 结果：%d 项通过，%d 项需处理' % (ok_n, bad_n))
print('=' * 58)
if sys.stdin and sys.stdin.isatty():
    input('\n回车关闭…')
sys.exit(0 if bad_n == 0 else 1)
