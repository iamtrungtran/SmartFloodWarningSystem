from datetime import datetime, timezone
from math import atan2, cos, radians, sin, sqrt
from typing import Optional
import hmac
import os
import random
import sqlite3
import statistics
import sys
import threading
import time
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

# Tránh UnicodeEncodeError khi in tiếng Việt/emoji trên stdout cp1252 của Windows
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

OFFLINE_TIMEOUT_SECONDS = int(os.getenv("OFFLINE_TIMEOUT_SECONDS", "300"))
TELEMETRY_API_KEY = os.getenv("TELEMETRY_API_KEY", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()

SPIKE_WINDOW = 5
MAX_DEPTH_JUMP_CM = 40.0
SAFE_MARGIN_CM = 2.0
CONFIRM_READINGS = 2

app = FastAPI(
    title="Smart Flood Warning System API",
    description="Hệ thống cảnh báo ngập lụt đô thị thời gian thực",
    version="1.1.0",
)

_raw_origins = os.getenv("ALLOWED_ORIGINS", "*").strip()
_allow_origins = ["*"] if _raw_origins == "*" else [o.strip() for o in _raw_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow_origins,
    allow_credentials=(_allow_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_PATH = os.getenv("DB_PATH", "flood_warning.db")
if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def verify_telemetry_key(x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")):
    if not TELEMETRY_API_KEY:
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, TELEMETRY_API_KEY):
        raise HTTPException(status_code=401, detail="API Key trạm đo không hợp lệ")


def verify_admin_token(x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token")):
    if not ADMIN_PASSWORD:
        return
    if not x_admin_token or not hmac.compare_digest(x_admin_token, ADMIN_PASSWORD):
        raise HTTPException(status_code=401, detail="Yêu cầu quyền Admin để thực hiện thao tác này")


def get_db_connection():
    return sqlite3.connect(DB_PATH, timeout=10.0)


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS stations (
            station_id TEXT PRIMARY KEY,
            station_name TEXT NOT NULL,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            warning_threshold_cm REAL DEFAULT 20.0,
            critical_threshold_cm REAL DEFAULT 40.0,
            installation_height_cm REAL DEFAULT 100.0,
            status TEXT DEFAULT 'active'
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS water_logs (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_id TEXT NOT NULL,
            water_depth_cm REAL,
            measured_distance_cm REAL NOT NULL,
            flood_depth_cm REAL,
            battery_pct REAL,
            recorded_at TEXT NOT NULL,
            FOREIGN KEY (station_id) REFERENCES stations (station_id)
        )
    """)

    # Migration an toàn cho DB tạo từ schema cũ
    for stmt in (
        "ALTER TABLE stations ADD COLUMN installation_height_cm REAL DEFAULT 100.0",
        "ALTER TABLE water_logs ADD COLUMN water_depth_cm REAL",
        "ALTER TABLE water_logs ADD COLUMN flood_depth_cm REAL",
    ):
        try:
            cursor.execute(stmt)
        except sqlite3.OperationalError:
            pass

    try:
        cursor.execute("ALTER TABLE water_logs ADD COLUMN measured_distance_cm REAL")
        cursor.execute(
            "UPDATE water_logs SET measured_distance_cm = water_depth_cm WHERE measured_distance_cm IS NULL"
        )
    except sqlite3.OperationalError:
        pass

    sample_stations = [
        ("ST_01", "Ngã tư Hàm Nghi - Nguyễn Văn Linh", 16.059962, 108.211129, 16.0, 30.0, 120.0, "active"),
        ("ST_02", "Đường Trưng Nữ Vương (Đoạn trũng)", 16.0520, 108.2205, 20.0, 35.0, 110.0, "active"),
        ("ST_03", "Khu vực Cầu Rồng - Đường 2/9", 16.0612, 108.2238, 25.0, 45.0, 130.0, "active"),
        ("station_danang_01", "Trạm ESP32 Thử Nghiệm (Nút giao Nguyễn Văn Linh)", 16.060771, 108.217159, 10.0, 23.0, 50.0, "active"),
    ]
    cursor.executemany("""
        INSERT OR IGNORE INTO stations (
            station_id, station_name, latitude, longitude,
            warning_threshold_cm, critical_threshold_cm, installation_height_cm, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, sample_stations)

    conn.commit()
    conn.close()

    # Bật WAL ngoài transaction để cho phép đọc song song với ghi
    wal_conn = sqlite3.connect(DB_PATH, timeout=10.0, isolation_level=None)
    wal_conn.execute("PRAGMA journal_mode=WAL")
    wal_conn.close()


init_db()


class TelemetryData(BaseModel):
    station_id: str = Field(..., example="station_danang_01")
    water_level: float = Field(..., ge=0.0, example=42.5, description="Khoảng cách đo từ cảm biến (cm)")
    battery_pct: Optional[float] = Field(None, ge=0.0, le=100.0, example=95.0)


def classify_level(depth: float, warn_th: float, crit_th: float, margin: float = 0.0) -> str:
    if depth >= crit_th + margin:
        return "CRITICAL"
    if depth >= warn_th + margin:
        return "WARNING"
    return "NORMAL"


@app.post("/api/v1/telemetry", tags=["IoT Sensors"], dependencies=[Depends(verify_telemetry_key)])
def receive_telemetry(data: TelemetryData):
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT station_name, installation_height_cm, warning_threshold_cm, critical_threshold_cm "
        "FROM stations WHERE station_id = ?",
        (data.station_id,),
    )
    station = cursor.fetchone()
    if not station:
        conn.close()
        raise HTTPException(status_code=404, detail="Trạm đo không tồn tại trong hệ thống")

    station_name, installation_height_cm, warn_th, crit_th = station
    now_str = datetime.now(timezone.utc).isoformat()
    measured_distance = data.water_level
    flood_depth = max(0.0, installation_height_cm - measured_distance)

    # Tầng 1: lọc spike bằng trung vị trượt
    cursor.execute(
        "SELECT flood_depth_cm FROM water_logs WHERE station_id = ? ORDER BY log_id DESC LIMIT ?",
        (data.station_id, SPIKE_WINDOW),
    )
    recent = [row[0] for row in cursor.fetchall() if row[0] is not None]

    if len(recent) >= 3:
        median = statistics.median(recent)
        if abs(flood_depth - median) > MAX_DEPTH_JUMP_CM:
            conn.close()
            return {
                "status": "ignored",
                "station_id": data.station_id,
                "station_name": station_name,
                "measured_distance_cm": measured_distance,
                "flood_depth_cm": flood_depth,
                "alert_level": "IGNORED_SPIKE",
                "message": "Giá trị bất thường, đã loại bỏ để tránh cảnh báo giả",
                "recorded_at": now_str,
            }

    # Tầng 2: yêu cầu xác nhận liên tiếp kèm biên an toàn khi leo thang cảnh báo
    cursor.execute(
        "SELECT flood_depth_cm FROM water_logs WHERE station_id = ? ORDER BY log_id DESC LIMIT 1",
        (data.station_id,),
    )
    last_row = cursor.fetchone()
    last_depth = last_row[0] if last_row and last_row[0] is not None else 0.0

    last_level = classify_level(last_depth, warn_th, crit_th)
    new_level_candidate = classify_level(flood_depth, warn_th, crit_th, SAFE_MARGIN_CM)

    needs_confirmation = (
        (last_level == "NORMAL" and new_level_candidate in ("WARNING", "CRITICAL"))
        or (last_level == "WARNING" and new_level_candidate == "CRITICAL")
    )

    if needs_confirmation:
        cursor.execute(
            "SELECT flood_depth_cm FROM water_logs WHERE station_id = ? ORDER BY log_id DESC LIMIT ?",
            (data.station_id, CONFIRM_READINGS),
        )
        confirm_window = [row[0] for row in cursor.fetchall() if row[0] is not None]
        threshold_to_check = (
            crit_th + SAFE_MARGIN_CM if new_level_candidate == "CRITICAL" else warn_th + SAFE_MARGIN_CM
        )
        confirmed_count = sum(1 for d in confirm_window if d >= threshold_to_check)

        if confirmed_count < CONFIRM_READINGS - 1:  # -1 vì bản ghi hiện tại chưa insert
            new_level_candidate = last_level

    cursor.execute(
        """
        INSERT INTO water_logs (station_id, water_depth_cm, measured_distance_cm, flood_depth_cm, battery_pct, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (data.station_id, flood_depth, measured_distance, flood_depth, data.battery_pct, now_str),
    )
    conn.commit()
    conn.close()

    alert_level = new_level_candidate
    if alert_level == "CRITICAL":
        message = "NGUY HIỂM: Nước ngập sâu, cấm xe gầm thấp di chuyển!"
    elif alert_level == "WARNING":
        message = "CẢNH BÁO: Mực nước đang dâng cao, chú ý an toàn."
    else:
        message = "Mực nước an toàn, xe cộ lưu thông bình thường."

    return {
        "status": "success",
        "station_id": data.station_id,
        "station_name": station_name,
        "measured_distance_cm": measured_distance,
        "flood_depth_cm": flood_depth,
        "alert_level": alert_level,
        "message": message,
        "recorded_at": now_str,
    }


@app.get("/api/v1/stations/status", tags=["Web Dashboard"])
def get_stations_status():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT s.station_id, s.station_name, s.latitude, s.longitude,
               s.warning_threshold_cm, s.critical_threshold_cm,
               l.flood_depth_cm, l.measured_distance_cm, l.battery_pct, l.recorded_at,
               s.installation_height_cm
        FROM stations s
        LEFT JOIN water_logs l ON s.station_id = l.station_id
        WHERE l.log_id = (
            SELECT MAX(log_id) FROM water_logs WHERE station_id = s.station_id
        ) OR l.log_id IS NULL
    """)
    rows = cursor.fetchall()
    conn.close()

    now_utc = datetime.now(timezone.utc)
    results = []

    for r in rows:
        station_id, station_name, latitude, longitude, warn_th, crit_th = r[:6]
        depth = r[6] if r[6] is not None else 0.0
        measured = r[7] if r[7] is not None else 0.0
        battery_pct = r[8]
        recorded_at = r[9]

        seconds_since_last = None
        connection_status = "offline"

        if recorded_at:
            try:
                last_dt = datetime.fromisoformat(recorded_at)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                seconds_since_last = (now_utc - last_dt).total_seconds()
                connection_status = "offline" if seconds_since_last > OFFLINE_TIMEOUT_SECONDS else "online"
            except ValueError:
                connection_status = "offline"

        if connection_status == "offline":
            color = "gray"
            level = "OFFLINE"
        else:
            level = classify_level(depth, warn_th, crit_th)
            if level == "CRITICAL":
                color = "red"
            elif level == "WARNING":
                color = "yellow"
            else:
                level = "SAFE"
                color = "green"

        results.append({
            "station_id": station_id,
            "station_name": station_name,
            "latitude": latitude,
            "longitude": longitude,
            "water_depth_cm": depth,
            "flood_depth_cm": depth,
            "measured_distance_cm": measured,
            "installation_height_cm": r[10] if r[10] is not None else 100.0,
            "battery_pct": battery_pct,
            "last_updated": recorded_at,
            "seconds_since_last": round(seconds_since_last) if seconds_since_last is not None else None,
            "connection_status": connection_status,
            "alert_level": level,
            "marker_color": color,
        })

    return {"stations": results}


class StationConfigUpdate(BaseModel):
    installation_height_cm: Optional[float] = Field(None, ge=10.0, le=1000.0)
    warning_threshold_cm: Optional[float] = Field(None, ge=0.0, le=500.0)
    critical_threshold_cm: Optional[float] = Field(None, ge=0.0, le=500.0)


@app.put("/api/v1/stations/{station_id}/config", tags=["Web Dashboard"], dependencies=[Depends(verify_admin_token)])
def update_station_config(station_id: str, cfg: StationConfigUpdate):
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT installation_height_cm, warning_threshold_cm, critical_threshold_cm "
        "FROM stations WHERE station_id = ?",
        (station_id,),
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "Trạm đo không tồn tại")

    old_install, old_warn, old_crit = row
    new_install = cfg.installation_height_cm if cfg.installation_height_cm is not None else old_install
    new_warn = cfg.warning_threshold_cm if cfg.warning_threshold_cm is not None else old_warn
    new_crit = cfg.critical_threshold_cm if cfg.critical_threshold_cm is not None else old_crit

    if new_warn >= new_crit:
        conn.close()
        raise HTTPException(400, "Ngưỡng cảnh báo phải nhỏ hơn ngưỡng nguy hiểm")

    cursor.execute(
        """
        UPDATE stations
        SET installation_height_cm = ?, warning_threshold_cm = ?, critical_threshold_cm = ?
        WHERE station_id = ?
        """,
        (new_install, new_warn, new_crit, station_id),
    )

    cursor.execute(
        """
        UPDATE water_logs
        SET flood_depth_cm = max(0.0, ? - measured_distance_cm)
        WHERE station_id = ? AND measured_distance_cm IS NOT NULL
        """,
        (new_install, station_id),
    )
    recalculated = cursor.rowcount

    conn.commit()
    conn.close()

    return {
        "status": "updated",
        "station_id": station_id,
        "installation_height_cm": new_install,
        "warning_threshold_cm": new_warn,
        "critical_threshold_cm": new_crit,
        "recalculated_logs": recalculated,
    }


DEFAULT_INSTALL_HEIGHTS = {"ST_01": 120.0, "ST_02": 110.0, "ST_03": 130.0}


def _reset_station_height(cursor, station_id: str, height: float) -> int:
    cursor.execute("UPDATE stations SET installation_height_cm = ? WHERE station_id = ?", (height, station_id))
    if cursor.rowcount == 0:
        return -1
    cursor.execute(
        """
        UPDATE water_logs
        SET flood_depth_cm = max(0.0, ? - measured_distance_cm)
        WHERE station_id = ? AND measured_distance_cm IS NOT NULL
        """,
        (height, station_id),
    )
    return cursor.rowcount


@app.post("/api/v1/stations/reset-heights", tags=["Web Dashboard"], dependencies=[Depends(verify_admin_token)])
def reset_virtual_station_heights():
    conn = get_db_connection()
    cursor = conn.cursor()
    results = {}
    for s_id, h in DEFAULT_INSTALL_HEIGHTS.items():
        n = _reset_station_height(cursor, s_id, h)
        if n >= 0:
            results[s_id] = {"installation_height_cm": h, "recalculated_logs": n}
    conn.commit()
    conn.close()
    return {"status": "reset", "stations": results}


@app.post("/api/v1/stations/{station_id}/config/reset", tags=["Web Dashboard"], dependencies=[Depends(verify_admin_token)])
def reset_station_height(station_id: str):
    if station_id not in DEFAULT_INSTALL_HEIGHTS:
        raise HTTPException(400, "Chỉ hỗ trợ reset cho trạm ảo thử nghiệm")
    h = DEFAULT_INSTALL_HEIGHTS[station_id]
    conn = get_db_connection()
    cursor = conn.cursor()
    n = _reset_station_height(cursor, station_id, h)
    conn.commit()
    conn.close()
    if n < 0:
        raise HTTPException(404, "Trạm đo không tồn tại")
    return {
        "status": "reset",
        "station_id": station_id,
        "installation_height_cm": h,
        "recalculated_logs": n,
    }


@app.get("/api/v1/stations/{station_id}/history", tags=["Web Dashboard"])
def get_station_history(station_id: str, limit: int = 10):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT flood_depth_cm, recorded_at FROM water_logs WHERE station_id = ? ORDER BY log_id DESC LIMIT ?",
        (station_id, limit),
    )
    rows = cursor.fetchall()
    conn.close()
    history = [{"depth": r[0], "time": r[1]} for r in reversed(rows)]
    return {"station_id": station_id, "history": history}


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_m = 6371000
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    return earth_radius_m * 2 * atan2(sqrt(a), sqrt(1 - a))


class RoutingRequest(BaseModel):
    start_lat: float
    start_lng: float
    dest_lat: float
    dest_lng: float
    vehicle_type: str = Field(default="ambulance", pattern="^(motorcycle|car|ambulance)$")


@app.post("/api/v1/routing", tags=["Smart Routing"])
async def calculate_safe_route(req: RoutingRequest):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT s.latitude, s.longitude, s.critical_threshold_cm,
               l.flood_depth_cm, l.recorded_at
        FROM stations s
        LEFT JOIN water_logs l ON s.station_id = l.station_id
            AND l.log_id = (SELECT MAX(log_id) FROM water_logs WHERE station_id = s.station_id)
    """)
    stations = cursor.fetchall()
    conn.close()

    safe_radius = {"motorcycle": 50, "car": 70, "ambulance": 90}[req.vehicle_type]
    now_utc = datetime.now(timezone.utc)
    flooded_stations = []

    for lat, lng, crit_th, depth, recorded in stations:
        if not recorded or not depth:
            continue
        try:
            last_dt = datetime.fromisoformat(recorded)
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            if (now_utc - last_dt).total_seconds() > OFFLINE_TIMEOUT_SECONDS:
                continue
        except ValueError:
            continue
        if depth >= crit_th:
            flooded_stations.append({"lat": lat, "lng": lng, "radius": safe_radius})

    coords_str = f"{req.start_lng},{req.start_lat};{req.dest_lng},{req.dest_lat}"
    osrm_url = f"https://router.project-osrm.org/route/v1/driving/{coords_str}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "alternatives": "3",
        "steps": "false",
    }

    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            resp = await client.get(osrm_url, params=params)
            if resp.status_code != 200:
                raise HTTPException(502, "Lỗi kết nối OSRM routing service")
            data = resp.json()
        except httpx.TimeoutException:
            raise HTTPException(504, "OSRM routing service timeout")
        except httpx.RequestError as e:
            raise HTTPException(502, f"Lỗi gọi OSRM: {e}")

    if data.get("code") != "Ok" or not data.get("routes"):
        raise HTTPException(400, "Không tìm thấy tuyến đường khả dụng")

    def route_is_safe(route_coords) -> bool:
        for pt_lng, pt_lat in route_coords:
            for flood in flooded_stations:
                if haversine_meters(pt_lat, pt_lng, flood["lat"], flood["lng"]) < flood["radius"]:
                    return False
        return True

    safe_routes = []
    for route in data["routes"]:
        coords = route["geometry"]["coordinates"]
        if route_is_safe(coords):
            safe_routes.append({
                "coords": coords,
                "distance": route["distance"],
                "duration": route["duration"],
            })

    if not safe_routes:
        fallback = data["routes"][0]
        return {
            "coordinates": fallback["geometry"]["coordinates"],
            "distance_m": round(fallback["distance"], 1),
            "distance_km": round(fallback["distance"] / 1000, 2),
            "duration_min": round(fallback["duration"] / 60, 1),
            "is_safe": False,
            "blocked_stations_count": len(flooded_stations),
            "warning": "Không tìm thấy tuyến an toàn hoàn toàn, đây là tuyến ngắn nhất có thể",
            "geojson": fallback["geometry"],
        }

    best_route = min(safe_routes, key=lambda r: r["distance"])
    return {
        "coordinates": best_route["coords"],
        "distance_m": round(best_route["distance"], 1),
        "distance_km": round(best_route["distance"] / 1000, 2),
        "duration_min": round(best_route["duration"] / 60, 1),
        "is_safe": True,
        "blocked_stations_count": len(flooded_stations),
        "geojson": {
            "type": "LineString",
            "coordinates": best_route["coords"],
        },
    }


SIMULATOR_INTERVAL_SECONDS = 4.0
SIM_RAMP_STEP_CM = 8.0  # Bước chuyển dần để tránh bị bộ lọc spike loại khi đổi kịch bản
SIM_MAX_DEPTH_CM = 80.0

SIMULATION_SCENARIOS = {
    "normal": {
        "label": "Bình thường (nước thấp, dao động nhẹ)",
        "stations": {"ST_01": 5.0, "ST_02": 8.0, "ST_03": 3.0},
        "noise_range": (-1.5, 1.5),
        "trend_range": (-0.3, 0.3),
    },
    "rain": {
        "label": "Mưa dông (nước dâng nhanh)",
        "stations": {"ST_01": 12.0, "ST_02": 18.0, "ST_03": 10.0},
        "noise_range": (-1.0, 1.0),
        "trend_range": (2.0, 4.5),
    },
    "flood": {
        "label": "Ngập nghiêm trọng (trạm vượt ngưỡng nguy hiểm)",
        "stations": {"ST_01": 28.0, "ST_02": 34.0, "ST_03": 42.0},
        "noise_range": (-1.0, 1.0),
        "trend_range": (0.5, 1.5),
    },
}

_simulator_state = {
    "running": False,
    "thread": None,
    "scenario": None,
    "levels": {},
    "started_at": None,
    "rounds_sent": 0,
    "last_error": None,
}


class SimulatorStartRequest(BaseModel):
    scenario: str = Field(default="rain")


def _simulator_worker(scenario_key: str):
    try:
        _simulator_loop(scenario_key)
    except Exception as e:
        _simulator_state["last_error"] = f"Simulator dừng do lỗi: {e}"
    finally:
        _simulator_state["running"] = False
        _simulator_state["scenario"] = None


def _simulator_loop(scenario_key: str):
    cfg = SIMULATION_SCENARIOS[scenario_key]
    targets = cfg["stations"]

    levels, reached = {}, {}
    conn = get_db_connection()
    for s_id in targets:
        row = conn.execute(
            "SELECT flood_depth_cm FROM water_logs WHERE station_id = ? ORDER BY log_id DESC LIMIT 1",
            (s_id,),
        ).fetchone()
        levels[s_id] = row[0] if row and row[0] is not None else 0.0
        reached[s_id] = False
    conn.close()

    _simulator_state["levels"] = levels
    _simulator_state["rounds_sent"] = 0
    _simulator_state["last_error"] = None

    while _simulator_state["running"]:
        noise_lo, noise_hi = cfg["noise_range"]
        trend_lo, trend_hi = cfg["trend_range"]

        for s_id in targets:
            if not _simulator_state["running"]:
                break

            cur = levels[s_id]
            if not reached[s_id]:
                gap = targets[s_id] - cur
                if abs(gap) <= SIM_RAMP_STEP_CM:
                    cur = targets[s_id]
                    reached[s_id] = True
                else:
                    cur += SIM_RAMP_STEP_CM if gap > 0 else -SIM_RAMP_STEP_CM
            else:
                cur += random.uniform(trend_lo, trend_hi) + random.uniform(noise_lo, noise_hi)

            levels[s_id] = round(min(SIM_MAX_DEPTH_CM, max(0.0, cur)), 1)

            try:
                conn = get_db_connection()
                row = conn.execute(
                    "SELECT installation_height_cm FROM stations WHERE station_id = ?",
                    (s_id,),
                ).fetchone()
                conn.close()
                if not row:
                    continue
                install_h = row[0] or 100.0
                measured_distance = max(15.0, install_h - max(0.0, _simulator_state["levels"][s_id]))

                receive_telemetry(
                    TelemetryData(
                        station_id=s_id,
                        water_level=round(measured_distance, 1),
                        battery_pct=round(random.uniform(85.0, 98.0), 1),
                    )
                )
                _simulator_state["rounds_sent"] += 1
            except Exception as e:
                _simulator_state["last_error"] = str(e)

        slept = 0.0
        while slept < SIMULATOR_INTERVAL_SECONDS and _simulator_state["running"]:
            time.sleep(0.25)
            slept += 0.25


@app.post("/api/v1/simulator/start", tags=["Simulator"], dependencies=[Depends(verify_admin_token)])
def start_simulator(req: SimulatorStartRequest):
    if req.scenario not in SIMULATION_SCENARIOS:
        raise HTTPException(400, f"Kịch bản không hợp lệ. Chọn: {', '.join(SIMULATION_SCENARIOS.keys())}")
    if _simulator_state["running"]:
        raise HTTPException(409, "Simulator đang chạy. Hãy dừng trước khi đổi kịch bản.")

    _simulator_state["running"] = True
    _simulator_state["scenario"] = req.scenario
    _simulator_state["started_at"] = datetime.now(timezone.utc).isoformat()
    _simulator_state["thread"] = threading.Thread(
        target=_simulator_worker, args=(req.scenario,), daemon=True
    )
    _simulator_state["thread"].start()

    return {
        "status": "started",
        "scenario": req.scenario,
        "scenario_label": SIMULATION_SCENARIOS[req.scenario]["label"],
        "stations": list(SIMULATION_SCENARIOS[req.scenario]["stations"].keys()),
        "interval_seconds": SIMULATOR_INTERVAL_SECONDS,
    }


@app.post("/api/v1/simulator/stop", tags=["Simulator"], dependencies=[Depends(verify_admin_token)])
def stop_simulator():
    if not _simulator_state["running"]:
        return {"status": "not_running"}

    _simulator_state["running"] = False
    thread = _simulator_state["thread"]
    if thread and thread.is_alive():
        thread.join(timeout=6.0)

    rounds = _simulator_state["rounds_sent"]
    _simulator_state["thread"] = None
    _simulator_state["scenario"] = None
    return {"status": "stopped", "rounds_sent": rounds}


@app.post("/api/v1/simulator/reset", tags=["Simulator"], dependencies=[Depends(verify_admin_token)])
def reset_simulator_results():
    stopped = False
    if _simulator_state["running"]:
        _simulator_state["running"] = False
        thread = _simulator_state["thread"]
        if thread and thread.is_alive():
            thread.join(timeout=6.0)
        stopped = True

    virtual_ids = list(DEFAULT_INSTALL_HEIGHTS.keys())
    conn = get_db_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in virtual_ids)
    cursor.execute(f"DELETE FROM water_logs WHERE station_id IN ({placeholders})", virtual_ids)
    deleted = cursor.rowcount
    conn.commit()
    conn.close()

    _simulator_state.update({
        "running": False,
        "thread": None,
        "scenario": None,
        "levels": {},
        "started_at": None,
        "rounds_sent": 0,
        "last_error": None,
    })

    return {
        "status": "reset",
        "simulator_stopped": stopped,
        "stations": virtual_ids,
        "deleted_logs": deleted,
    }


@app.get("/api/v1/simulator/status", tags=["Simulator"])
def get_simulator_status():
    return {
        "running": _simulator_state["running"],
        "scenario": _simulator_state["scenario"],
        "scenario_label": (
            SIMULATION_SCENARIOS[_simulator_state["scenario"]]["label"]
            if _simulator_state["scenario"]
            else None
        ),
        "levels": dict(_simulator_state["levels"]),
        "rounds_sent": _simulator_state["rounds_sent"],
        "started_at": _simulator_state["started_at"],
        "last_error": _simulator_state["last_error"],
    }


@app.get("/api/v1/auth/status", tags=["Auth"])
def get_auth_status():
    return {
        "admin_required": bool(ADMIN_PASSWORD),
        "telemetry_key_required": bool(TELEMETRY_API_KEY),
    }


@app.post("/api/v1/auth/verify", tags=["Auth"], dependencies=[Depends(verify_admin_token)])
def verify_admin_login():
    return {"status": "ok", "admin": True}


@app.get("/health", tags=["System"])
def health_check():
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1")
        conn.close()
        return {"status": "ok", "database": "ok"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Database error: {e}")


@app.get("/", tags=["Web Dashboard"])
def serve_dashboard():
    html_path = os.path.join(os.path.dirname(__file__), "index.html")
    return FileResponse(html_path, media_type="text/html")
