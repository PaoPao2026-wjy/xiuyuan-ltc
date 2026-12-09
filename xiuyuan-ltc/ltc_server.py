# -*- coding: utf-8 -*-
"""
休元外贸 LTC 系统 · 启动器（2026-11-30）

业务代码都在 ltc_app.py 里。
本文件只做三件事：占住端口、把请求转给 ltc_app.H、发现 ltc_app.py 被改就原地换新的。

=> 以后改后端只改 ltc_app.py，不用重启、不用关窗口、不会多个 python 进程。
"""
import importlib.util
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, 'ltc_app.py')

_st = {'key': None, 'mod': None, 'bad': ''}


def load_app():
    """按 mtime+size 判断是否变了；变了就重新执行一遍 ltc_app.py"""
    try:
        s = os.stat(APP)
        key = (int(s.st_mtime), s.st_size)
    except Exception:
        return _st['mod']
    if _st['mod'] is not None and _st['key'] == key:
        return _st['mod']
    try:
        spec = importlib.util.spec_from_file_location('ltc_app', APP)
        mod = importlib.util.module_from_spec(spec)
        sys.modules['ltc_app'] = mod
        spec.loader.exec_module(mod)
        try:
            mod.init()          # 幂等：新加的表会在热加载后自动建出来
        except Exception:
            pass
        _st['mod'] = mod
        _st['key'] = key
        _st['bad'] = ''
        print('[热加载] ltc_app.py 已生效 (%s)' % time.strftime('%H:%M:%S'))
    except Exception:
        _st['bad'] = traceback.format_exc()
        _st['key'] = key          # 记下这一版是坏的，别每个请求都重试一遍
        print('[热加载失败] 继续用旧版本跑：\n' + _st['bad'])
    return _st['mod']


class Proxy(BaseHTTPRequestHandler):
    """只负责转交，不写业务"""
    server_version = 'XiuYuanLTC/2.2'

    def log_message(self, *a):
        pass

    def _dispatch(self, verb):
        mod = load_app()
        if mod is None or not hasattr(mod, 'H'):
            body = b'{"error":"backend not loaded","detail":"check ltc_app.py"}'
            self.send_response(500)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass
            return
        H = mod.H
        try:
            self.__class__ = H       # 本请求直接变成新的 H，走最新代码
            return getattr(self, verb)()
        except TypeError:
            shim = H.__new__(H)
            shim.__dict__ = self.__dict__
            return getattr(shim, verb)()

    def do_GET(self):
        return self._dispatch('do_GET')

    def do_POST(self):
        return self._dispatch('do_POST')

    def do_PUT(self):
        return self._dispatch('do_PUT')

    def do_DELETE(self):
        return self._dispatch('do_DELETE')


def main():
    mod = load_app()
    if mod is None:
        print('ltc_app.py 载入失败，无法启动')
        sys.exit(1)
    port = getattr(mod, 'PORT0', 8911)
    srv = None
    for _ in range(20):
        try:
            srv = ThreadingHTTPServer(('0.0.0.0', port), Proxy)
            break
        except OSError:
            port += 1
    if srv is None:
        print('没有可用端口')
        sys.exit(1)
    url = 'http://127.0.0.1:%d/' % port
    lan = ''
    try:
        for _i in socket.getaddrinfo(socket.gethostname(), None):
            _a = _i[4][0]
            if _a.count('.') == 3 and not _a.startswith('127.'):
                lan = _a
                break
    except Exception:
        lan = ''
    print('=' * 60)
    print(' 休元外贸 LTC 系统已启动（热加载模式）')
    print('  本机访问: ' + url)
    if lan:
        print('  同事访问: http://%s:%d/' % (lan, port))
    print('  数据文件: ' + str(getattr(mod, 'DB', 'ltc.db')))
    print('  改后端只改 ltc_app.py，保存即生效，不用重启')
    print('=' * 60)

    if '--no-open' not in sys.argv:
        def openit():
            if os.name != 'nt' and not os.environ.get('DISPLAY'):
                return      # Linux 服务器无桌面，不弹浏览器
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
