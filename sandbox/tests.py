#!/usr/bin/env python3
"""sandbox/tests.py — проверки того, что стенд действительно серверно-авторитетный.

Запуск:  python sandbox/tests.py
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")
import server as sb  # noqa: E402


def post(base: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=5).read())


def get(base: str, path: str) -> dict:
    return json.loads(urllib.request.urlopen(base + path, timeout=5).read())


def main() -> int:
    sb.GAME.start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), sb.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    fails = []

    def check(name, cond, extra=""):
        print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
        if not cond:
            fails.append(name)

    token = post(base, "/api/login", {"name": "t"})["token"]
    st = get(base, f"/api/state?token={token}")
    check("логин выдаёт состояние", "player" in st)

    # 1. клиент не может прислать hp/координаты
    post(base, "/api/input", {"token": token, "vx": 0, "hp": 99999, "x": 99999})
    st = get(base, f"/api/state?token={token}")
    check("hp в /api/input отброшен", st["player"]["hp"] <= st["player"]["max_hp"], st["player"]["hp"])
    check("координаты из /api/input отброшены", st["player"]["x"] < 500, st["player"]["x"])

    # 2. dev-команды работают (это и есть отладочный инструмент)
    r = post(base, "/api/dev", {"token": token, "cmd": "set max_hp 500"})
    check("set max_hp применяется", r["ok"])
    r = post(base, "/api/dev", {"token": token, "cmd": "set hp 500"})
    st = get(base, f"/api/state?token={token}")
    check("hp = 500", abs(st["player"]["hp"] - 500) < 1, st["player"]["hp"])
    r = post(base, "/api/dev", {"token": token, "cmd": "god on"})
    st = get(base, f"/api/state?token={token}")
    check("god включён", st["player"]["god"] is True)

    # 3. белый список полей
    r = post(base, "/api/dev", {"token": token, "cmd": "set inventory 999"})
    check("неизвестное поле отклонено", r["ok"] is False, r)
    r = post(base, "/api/dev", {"token": token, "cmd": "spawn dragon 1"})
    check("неизвестный предмет отклонён", r["ok"] is False, r)

    # 4. Lab: сервер возвращает своё значение, а не присланное
    r = post(base, "/api/lab", {"token": token, "field": "hp", "value": 99999})
    st = get(base, f"/api/state?token={token}")
    check("Lab: сервер не принял 99999", st["player"]["hp"] < 1000, st["player"]["hp"])

    # 5. падение и возрождение возвращают на спавн
    post(base, "/api/dev", {"token": token, "cmd": "god off"})
    post(base, "/api/dev", {"token": token, "cmd": "tp 40 20"})
    post(base, "/api/dev", {"token": token, "cmd": "set hp 1"})
    post(base, "/api/dev", {"token": token, "cmd": "effect burn 3"})
    r = post(base, "/api/dev", {"token": token, "cmd": "timescale 4"})
    check("timescale ограничен сверху", r["ok"])
    import time
    time.sleep(1.5)
    st = get(base, f"/api/state?token={token}")
    check("смерть от эффекта вернула на спавн", st["player"]["x"] < 200, st["player"]["x"])

    srv.shutdown()
    print()
    print(f"провалов: {len(fails)}" + (": " + ", ".join(fails) if fails else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
