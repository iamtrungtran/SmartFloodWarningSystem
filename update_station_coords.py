"""
Công cụ sửa toạ độ trạm trong flood_warning.db bằng tay.

Cách dùng:
  1. Sửa dict COORDS bên dưới (lat, lng) theo vị trí thật của từng trạm.
  2. Chạy:  python update_station_coords.py

Lý do phải dùng script này: main.py seed trạm bằng INSERT OR IGNORE,
nên sửa toạ độ trong main.py KHÔNG ghi đè các dòng đã có sẵn trong DB.
"""

import sqlite3
import sys

DB_PATH = "flood_warning.db"

# ===== SỬA TOẠ ĐỘ Ở ĐÂY =====
# station_id -> (latitude, longitude)
COORDS = {
    "ST_01":            (16.0604, 108.2121),   # Ngã tư Hàm Nghi - Nguyễn Văn Linh
    "ST_02":            (16.0520, 108.2205),   # Trưng Nữ Vương (đoạn trũng)
    "ST_03":            (16.0612, 108.2238),   # Cầu Rồng - Đường 2/9
    "station_danang_01": (16.0580, 108.2145),  # Trạm ESP32 thử nghiệm (toạ độ riêng)
}
# ============================


def main() -> int:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    print("Trước khi sửa:")
    for sid, lat, lng in cur.execute(
        "SELECT station_id, latitude, longitude FROM stations ORDER BY station_id"
    ):
        print(f"  {sid:<20} {lat}, {lng}")

    missing = []
    for sid, (lat, lng) in COORDS.items():
        cur.execute(
            "UPDATE stations SET latitude = ?, longitude = ? WHERE station_id = ?",
            (lat, lng, sid),
        )
        if cur.rowcount == 0:
            missing.append(sid)

    conn.commit()

    print("\nSau khi sửa:")
    for sid, lat, lng in cur.execute(
        "SELECT station_id, latitude, longitude FROM stations ORDER BY station_id"
    ):
        print(f"  {sid:<20} {lat}, {lng}")

    conn.close()

    if missing:
        print(f"\nCẢNH BÁO: không tìm thấy trạm trong DB: {', '.join(missing)}")
    print("\nXong. Đổi toạ độ trong main.py nữa để lần seed sau không lệch lại.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
