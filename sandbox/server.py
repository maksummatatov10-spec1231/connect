#!/usr/bin/env python3
"""sandbox/server.py — серверно-авторитетный тестовый стенд с dev-консолью.

Идея: все характеристики игрока живут на сервере, клиент только рисует и шлёт
намерения. Отладочные команды тоже серверные (`/api/dev`) — ровно как в dev-сборке
нормальной игры. Поэтому «чит» здесь работает, а «правка памяти на клиенте» — нет,
и это видно в панели Lab.

Запуск:
    python sandbox/server.py            # http://localhost:8000
    python sandbox/server.py --port 9000 --host 0.0.0.0
"""
from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

TILE = 32
MAP_W, MAP_H = 220, 40
DT = 1.0 / 60.0
TICK_HZ = 60

WALK_SPEED = 220.0
JUMP_POWER = 620.0
GRAVITY = 1800.0
MAX_FALL = 1400.0

ITEMS = {
    "iron_sword": {"name": "Железный меч", "damage": 14, "speed": 0},
    "diamond_pick": {"name": "Алмазная кирка", "damage": 6, "speed": 0},
    "bow": {"name": "Лук", "damage": 10, "speed": 0},
    "potion_heal": {"name": "Лечебное зелье", "heal": 30},
    "potion_speed": {"name": "Зелье скорости", "effect": ["speed", 20.0]},
    "armor_iron": {"name": "Железный нагрудник", "defense": 9},
    "armor_zartane": {"name": "Зартанские доспехи", "defense": 24},
    "torch": {"name": "Факел"},
    "coal": {"name": "Уголь"},
    "block_stone": {"name": "Камень"},
}

FIELD_WHITELIST = {"hp", "max_hp", "speed", "jump", "gravity", "level", "oxygen"}


def now() -> float:
    return time.time()


class World:
    """Простая карта: земля, платформы, пара ям. Достаточно, чтобы тестировать движение."""

    def __init__(self) -> None:
        self.solid = bytearray(MAP_W * MAP_H)
        rnd = random.Random(7)
        for x in range(MAP_W):
            for y in range(30, MAP_H):
                self.solid[y * MAP_W + x] = 1
        # платформы
        for x0, y0, w in ((10, 24, 8), (26, 20, 6), (40, 26, 10), (60, 22, 5), (75, 18, 9)):
            for x in range(x0, min(MAP_W, x0 + w)):
                self.solid[y0 * MAP_W + x] = 1
                self.solid[(y0 + 1) * MAP_W + x] = 1
        # ямы
        for x0 in (20, 55, 90):
            for x in range(x0, x0 + 4):
                for y in range(30, MAP_H):
                    self.solid[y * MAP_W + x] = 0
        self.spawn = (3 * TILE, 28 * TILE)

    def is_solid(self, tx: int, ty: int) -> bool:
        if tx < 0 or tx >= MAP_W or ty < 0:
            return True
        if ty >= MAP_H:
            return False
        return bool(self.solid[ty * MAP_W + tx])


def make_player(name: str) -> dict:
    return {
        "name": name,
        "x": 3 * TILE, "y": 28 * TILE, "vx": 0.0, "vy": 0.0,
        "w": 20, "h": 44,
        "hp": 100.0, "max_hp": 100.0,
        "speed": WALK_SPEED, "jump": JUMP_POWER, "gravity": GRAVITY,
        "level": 1, "oxygen": 100.0,
        "god": False, "fly": False, "noclip": False,
        "on_ground": False, "facing": 1,
        "inventory": {}, "effects": {},
        "hurt_cd": 0.0,
    }


class Game:
    def __init__(self) -> None:
        self.world = World()
        self.lock = threading.RLock()
        self.players: dict[str, dict] = {}
        self.mobs = [
            {"id": 1, "x": 18 * TILE, "y": 29 * TILE - 24, "w": 28, "h": 24, "hp": 40,
             "vx": 60.0, "kind": "boar", "dir": 1},
            {"id": 2, "x": 34 * TILE, "y": 25 * TILE - 24, "w": 28, "h": 24, "hp": 55,
             "vx": 45.0, "kind": "spider", "dir": 1},
            {"id": 3, "x": 70 * TILE, "y": 29 * TILE - 24, "w": 28, "h": 24, "hp": 80,
             "vx": 70.0, "kind": "zombie", "dir": 1},
        ]
        self.tick = 0
        self.timescale = 1.0
        self.events: list[dict] = []
        self.started = now()

    # ------------------------------------------------------------------ лог
    def log(self, kind: str, text: str) -> None:
        self.events.append({"t": round(now() - self.started, 2), "kind": kind, "text": text})
        del self.events[:-120]

    # ------------------------------------------------------------- сессии
    def login(self, name: str) -> tuple[str, dict]:
        token = secrets.token_hex(8)
        with self.lock:
            p = make_player(name or "dev")
            self.players[token] = p
            self.log("info", f"вошёл {p['name']} (сессия {token[:6]})")
        return token, p

    # --------------------------------------------------------------- тик
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        last = time.perf_counter()
        acc = 0.0
        while True:
            t = time.perf_counter()
            acc += (t - last) * self.timescale
            last = t
            steps = 0
            while acc >= DT and steps < 8:
                with self.lock:
                    self.step(DT)
                acc -= DT
                steps += 1
            time.sleep(0.002)

    def step(self, dt: float) -> None:
        self.tick += 1
        for p in self.players.values():
            self.step_player(p, dt)
        for m in self.mobs:
            m["x"] += m["vx"] * m["dir"] * dt
            if not self.world.is_solid(int((m["x"] + m["w"] / 2) / TILE), int((m["y"] + m["h"] + 4) / TILE)):
                m["dir"] *= -1

    def step_player(self, p: dict, dt: float) -> None:
        # эффекты
        for name in list(p["effects"]):
            eff = p["effects"][name]
            eff["left"] -= dt * self.timescale
            if name == "healing":
                p["hp"] = min(p["max_hp"], p["hp"] + eff.get("rate", 5.0) * dt)
            elif name == "burn":
                if not p["god"]:
                    p["hp"] -= eff.get("rate", 3.0) * dt
            elif name == "speed":
                pass
            if eff["left"] <= 0:
                del p["effects"][name]
                self.log("effect", f"{p['name']}: эффект {name} закончился")

        if p["hp"] <= 0 and not p["god"]:
            p["hp"] = p["max_hp"]
            p["x"], p["y"] = self.world.spawn
            p["vx"] = p["vy"] = 0.0
            self.log("death", f"{p['name']} погиб и возродился на спавне")

        speed = p["speed"] * (1.5 if "speed" in p["effects"] else 1.0)
        p["vx"] = p.get("intent_vx", 0.0) * speed
        if p["vy"] < MAX_FALL:
            p["vy"] += p["gravity"] * dt
        if p["fly"]:
            p["vy"] = p.get("intent_vy", 0.0) * speed

        if p["noclip"]:
            p["x"] += p["vx"] * dt
            p["y"] += p["vy"] * dt
            return

        # X
        p["x"] += p["vx"] * dt
        self._resolve(p, "x")
        # Y
        before = p["vy"]
        p["y"] += p["vy"] * dt
        p["on_ground"] = False
        self._resolve(p, "y")
        if p["on_ground"] and before > 0:
            p["vy"] = 0.0

        # урон от мобов
        p["hurt_cd"] = max(0.0, p["hurt_cd"] - dt)
        for m in self.mobs:
            if (abs((m["x"] + m["w"] / 2) - (p["x"] + p["w"] / 2)) < (m["w"] + p["w"]) / 2
                    and abs((m["y"] + m["h"] / 2) - (p["y"] + p["h"] / 2)) < (m["h"] + p["h"]) / 2):
                if p["hurt_cd"] <= 0 and not p["god"]:
                    dmg = 8
                    p["hp"] -= dmg
                    p["hurt_cd"] = 0.8
                    self.log("hit", f"{m['kind']} укусил {p['name']} на {dmg}")

    def _resolve(self, p: dict, axis: str) -> None:
        x0 = int(p["x"] // TILE) - 1
        x1 = int((p["x"] + p["w"]) // TILE) + 1
        y0 = int(p["y"] // TILE) - 1
        y1 = int((p["y"] + p["h"]) // TILE) + 1
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                if not self.world.is_solid(tx, ty):
                    continue
                bx, by = tx * TILE, ty * TILE
                if (p["x"] + p["w"] <= bx or p["x"] >= bx + TILE
                        or p["y"] + p["h"] <= by or p["y"] >= by + TILE):
                    continue
                if axis == "x":
                    if p["vx"] > 0:
                        p["x"] = bx - p["w"]
                    elif p["vx"] < 0:
                        p["x"] = bx + TILE
                else:
                    if p["vy"] > 0:
                        p["y"] = by - p["h"]
                        p["on_ground"] = True
                        p["vy"] = 0.0
                    elif p["vy"] < 0:
                        p["y"] = by + TILE
                        p["vy"] = 0.0

    # ------------------------------------------------------------ команды
    def dev(self, p: dict, cmd: str) -> dict:
        """Отладочная команда. Выполняется на сервере — это и есть dev-инструмент."""
        parts = cmd.strip().split()
        if not parts:
            return {"ok": False, "error": "пустая команда"}
        head, args = parts[0].lower(), parts[1:]

        def num(i: int, default: float = 0.0) -> float:
            try:
                return float(args[i])
            except (IndexError, ValueError):
                return default

        if head == "set":
            if len(args) < 2:
                return {"ok": False, "error": "set <поле> <значение>; поля: " + ", ".join(sorted(FIELD_WHITELIST))}
            field, value = args[0], num(1)
            if field not in FIELD_WHITELIST:
                return {"ok": False, "error": f"поле {field} не разрешено"}
            p[field] = value
            p["max_hp"] = max(p["max_hp"], p["hp"]) if field == "hp" else p["max_hp"]
            self.log("dev", f"{p['name']}: {field} = {value}")
            return {"ok": True, "text": f"{field} = {value}"}

        if head in ("god", "fly", "noclip"):
            value = (args[0].lower() in ("on", "1", "true", "yes")) if args else (not p[head])
            p[head] = value
            self.log("dev", f"{p['name']}: {head} = {value}")
            return {"ok": True, "text": f"{head} = {value}"}

        if head == "tp":
            if len(args) < 2:
                return {"ok": False, "error": "tp <x> <y> (в тайлах)"}
            p["x"], p["y"] = num(0) * TILE, num(1) * TILE
            p["vx"] = p["vy"] = 0.0
            self.log("dev", f"{p['name']}: телепорт в {args[0]},{args[1]}")
            return {"ok": True, "text": f"tp {args[0]},{args[1]}"}

        if head == "spawn":
            if not args:
                return {"ok": False, "error": "spawn <id> [кол-во]; id: " + ", ".join(ITEMS)}
            item = args[0]
            count = int(num(1, 1))
            if item not in ITEMS:
                return {"ok": False, "error": f"нет предмета {item}; есть: " + ", ".join(ITEMS)}
            p["inventory"][item] = p["inventory"].get(item, 0) + count
            self.log("dev", f"{p['name']}: +{count}×{item}")
            return {"ok": True, "text": f"+{count}×{item} ({ITEMS[item]['name']})"}

        if head == "effect":
            if not args:
                return {"ok": False, "error": "effect <speed|healing|burn|levitation|invisibility> [сек]"}
            name = args[0]
            secs = num(1, 10.0)
            p["effects"][name] = {"left": secs, "rate": 5.0 if name == "healing" else 3.0}
            self.log("dev", f"{p['name']}: эффект {name} на {secs} с")
            return {"ok": True, "text": f"effect {name} {secs}s"}

        if head == "cleareffects":
            p["effects"].clear()
            return {"ok": True, "text": "эффекты сброшены"}

        if head == "heal":
            p["hp"] = p["max_hp"]
            return {"ok": True, "text": "HP восстановлено"}

        if head == "reset":
            token_name = p["name"]
            fresh = make_player(token_name)
            p.update(fresh)
            self.log("dev", f"{token_name}: состояние сброшено")
            return {"ok": True, "text": "состояние сброшено"}

        if head == "timescale":
            self.timescale = max(0.1, min(8.0, num(0, 1.0)))
            self.log("dev", f"timescale = {self.timescale}")
            return {"ok": True, "text": f"timescale = {self.timescale}"}

        if head == "mobs":
            self.mobs.clear()
            return {"ok": True, "text": "мобы убраны"}

        if head == "help":
            return {"ok": True, "text": (
                "set <hp|max_hp|speed|jump|gravity|level|oxygen> <v> | god|fly|noclip [on|off] | "
                "tp <x> <y> | spawn <id> [n] | effect <name> [s] | cleareffects | heal | reset | "
                "timescale <x> | mobs | help")}

        return {"ok": False, "error": f"неизвестная команда: {head} (help)"}

    # ------------------------------------------------------- «клиентский чит»
    def lab_tamper(self, p: dict, field: str, value: float) -> dict:
        """Имитация наивного клиентского чита: значение принимается клиентом, но
        следующий тик сервер присылает своё — и на экране видно расхождение."""
        self.log("lab", f"клиент пытается выставить {field} = {value} локально")
        self.log("lab", "сервер: значение не принято, в снапшоте снова своё")
        return {"ok": True, "server_value": p.get(field), "claimed": value}

    # ------------------------------------------------------------- снапшот
    def snapshot(self, token: str) -> dict:
        p = self.players.get(token)
        if p is None:
            return {"error": "нет сессии"}
        return {
            "tick": self.tick,
            "server_time": round(now() - self.started, 2),
            "timescale": self.timescale,
            "player": {k: p[k] for k in (
                "name", "x", "y", "vx", "vy", "w", "h", "hp", "max_hp", "speed", "jump",
                "gravity", "level", "oxygen", "god", "fly", "noclip", "on_ground", "facing")},
            "inventory": p["inventory"],
            "effects": {k: round(v["left"], 2) for k, v in p["effects"].items()},
            "mobs": [{"id": m["id"], "x": m["x"], "y": m["y"], "w": m["w"], "h": m["h"],
                      "kind": m["kind"]} for m in self.mobs],
            "events": self.events[-12:],
            "items": ITEMS,
            "map": {"w": MAP_W, "h": MAP_H, "tile": TILE},
        }


GAME = Game()


class Handler(BaseHTTPRequestHandler):
    server_version = "OrionSandbox/1.0"

    def log_message(self, fmt, *a):  # тише в консоли
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            html = open(os.path.join(os.path.dirname(__file__), "web", "index.html"), "rb").read()
            return self._send(200, html, "text/html; charset=utf-8")
        if path == "/map":
            with GAME.lock:
                return self._json({"solid": bytes(GAME.world.solid).hex(), "w": MAP_W, "h": MAP_H, "tile": TILE})
        if path == "/api/state":
            q = parse_qs(urlparse(self.path).query)
            token = (q.get("token") or [""])[0]
            with GAME.lock:
                return self._json(GAME.snapshot(token))
        return self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        body = self._body()
        token = body.get("token", "")
        with GAME.lock:
            p = GAME.players.get(token)
            if path == "/api/login":
                t, player = GAME.login(body.get("name") or "dev")
                return self._json({"token": t, "player": player["name"]})
            if path == "/api/input":
                if p is None:
                    return self._json({"error": "нет сессии"}, 403)
                # клиент присылает ТОЛЬКО намерения; никаких hp/координат
                p["intent_vx"] = max(-1.0, min(1.0, float(body.get("vx", 0))))
                p["intent_vy"] = max(-1.0, min(1.0, float(body.get("vy", 0))))
                p["facing"] = 1 if p["intent_vx"] >= 0 else -1
                if body.get("jump") and (p["on_ground"] or p["fly"]):
                    p["vy"] = -p["jump"] if not p["fly"] else p["vy"]
                # если клиент прислал что-то своё — это отбрасывается и видно в логе
                if any(k in body for k in ("hp", "x", "y", "speed")):
                    GAME.log("lab", f"клиент прислал защищённые поля {[k for k in ('hp','x','y','speed') if k in body]} — отброшено")
                return self._json({"ok": True, "tick": GAME.tick})
            if path == "/api/dev":
                if p is None:
                    return self._json({"error": "нет сессии"}, 403)
                return self._json(GAME.dev(p, body.get("cmd", "")))
            if path == "/api/lab":
                if p is None:
                    return self._json({"error": "нет сессии"}, 403)
                return self._json(GAME.lab_tamper(p, body.get("field", "hp"), float(body.get("value", 0))))
        return self._json({"error": "not found"}, 404)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    GAME.start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    print(f"sandbox: http://{args.host}:{args.port}  (dev-консоль — F1 в браузере)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("стоп")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
