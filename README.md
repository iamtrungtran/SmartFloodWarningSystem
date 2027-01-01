<div align="center">

# 🌊 Smart Flood Warning & Safe Routing System

**Hệ thống giám sát ngập lụt đô thị thời gian thực tích hợp trạm đo IoT, thuật toán chống nhiễu hai tầng và định tuyến thông minh tránh ngập trên bản đồ OpenStreetMap**

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![ESP32](https://img.shields.io/badge/ESP32-Arduino%20C++-E7352C?style=flat-square&logo=espressif&logoColor=white)](https://www.espressif.com/)
[![Leaflet](https://img.shields.io/badge/Leaflet-1.9.4-199900?style=flat-square&logo=leaflet&logoColor=white)](https://leafletjs.com/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-EAB308?style=flat-square)](#ban-quyen)

</div>

---

## 📑 Mục lục

- [Giới thiệu](#gioi-thieu)
- [Tính năng chính](#tinh-nang)
- [Kiến trúc hệ thống](#kien-truc)
- [Thuật toán cốt lõi](#thuat-toan)
- [Phần cứng & Cấu hình trạm ESP32](#phan-cung)
- [Cấu trúc dự án](#cau-truc)
- [Cài đặt cục bộ & Triển khai Cloud](#cai-dat)
- [Danh mục API](#api)
- [Kết quả kiểm thử & Đánh giá](#ket-qua)
- [Công nghệ sử dụng](#cong-nghe)
- [Bản quyền & Giấy phép](#ban-quyen)

---

<a id="gioi-thieu"></a>
## 📌 Giới thiệu

**Smart Flood Warning & Safe Routing System** là hệ thống giám sát ngập lụt đô thị theo thời gian thực (mô hình thử nghiệm tại trung tâm TP. Đà Nẵng), kết nối trọn vẹn từ phần cứng đến giao diện người dùng:

1. **Trạm đo IoT chi phí thấp (~380.000 VNĐ/trạm):** Vi điều khiển `ESP32` kết hợp cảm biến siêu âm chống nước IP68 `JSN-SR04T` (biến thể `RCWL-1655`).
2. **Máy chủ xử lý (`FastAPI` + `SQLite WAL`):** Tiếp nhận telemetry (hỗ trợ HTTPS & `X-API-Key`), quy đổi mực nước ngập, áp dụng **thuật toán chống nhiễu hai tầng** và tính toán **định tuyến tránh ngập** qua OSRM.
3. **Giao diện Web Dashboard (`Leaflet.js` + `Vanilla JS`):** Hiển thị trạng thái ngập thời gian thực trên nền bản đồ OpenStreetMap, biểu đồ xu hướng sparkline, dự báo mưa 6 giờ tới, phân quyền Admin và trình mô phỏng kịch bản ngập trực tiếp.

---

<a id="tinh-nang"></a>
## ✨ Tính năng chính

- **Đo mực nước liên tục tại biên:** Trạm ESP32 đo 5 mẫu lấy trung vị (median), loại bỏ vùng mù `< 20 cm`, tự động quét và kết nối lại WiFi, gửi JSON qua `HTTP/HTTPS POST` mỗi `5 giây` kèm header `X-API-Key`.
- **Quy đổi & lưu trữ dữ liệu bất biến:** Lưu song song khoảng cách đo thô (`measured_distance_cm`) và độ sâu ngập thực tế (`flood_depth_cm = max(0, installation_height_cm - measured_distance_cm)`). Khi hiệu chỉnh chiều cao lắp đặt trên Dashboard, hệ thống tự động tính lại toàn bộ lịch sử.
- **Thuật toán chống nhiễu hai tầng:**
  - *Tầng 1 (Sliding Median Spike Filter):* So sánh với trung vị 5 bản ghi gần nhất, loại bỏ gói tin đột biến lệch quá `40 cm`.
  - *Tầng 2 (Hysteresis Confirmation):* Yêu cầu vượt ngưỡng thêm biên an toàn `2 cm` trong `2` lần đo liên tiếp để leo thang cảnh báo (`NORMAL → WARNING → CRITICAL`), hạ mức ngay khi nước rút.
- **Giám sát trạng thái kết nối:** Tự động chuyển trạm sang `OFFLINE` (marker xám và loại khỏi ràng buộc định tuyến) nếu quá `300 giây` không có tín hiệu mới.
- **Định tuyến thông minh né ngập:** Truy vấn **OSRM** lấy tối đa 3 phương án trên đường thực OpenStreetMap, kiểm tra hình học bằng công thức **Haversine** với bán kính an toàn theo loại phương tiện:
  - 🏍️ **Xe máy:** `50 m` · 🚗 **Ô tô:** `70 m` · 🚑 **Xe cứu thương:** `90 m`
  - Nếu mọi tuyến đều cắt vùng ngập, hệ thống trả về tuyến ngắn nhất kèm cờ `is_safe: false` và cảnh báo.
- **Bảo mật & phân quyền khi chạy public:**
  - Khóa các thao tác quản trị (cấu hình chiều cao trạm, bật/tắt/reset Simulator) bằng biến môi trường `ADMIN_PASSWORD` (`X-Admin-Token`), khách truy cập công khai chỉ xem bản đồ và định tuyến.
  - Khóa endpoint `/api/v1/telemetry` bằng `TELEMETRY_API_KEY` (`X-API-Key`) để chặn dữ liệu giả từ bên ngoài.
- **Dashboard trực quan & Trình mô phỏng tích hợp:**
  - Cập nhật mỗi `8 giây` không gây nhấp nháy, marker SVG theo trạng thái, vòng tròn vùng cảnh báo (`60 m`) và vùng nguy hiểm (`90 m`).
  - Sparkline 12 điểm gần nhất, danh sách sự kiện cảnh báo (bấm để `flyTo` tới trạm), thông báo Toast.
  - Widget dự báo thời tiết & mưa 6 giờ tới qua **Open-Meteo API** (miễn phí, không cần API key).
  - Trình mô phỏng trạm ảo tích hợp sẵn 3 kịch bản (`normal`, `rain`, `flood`).

---

<a id="kien-truc"></a>
## 🏗️ Kiến trúc hệ thống

```mermaid
flowchart LR
    A["ESP32 + JSN-SR04T<br/>(Median 5 mẫu, lọc 20–400 cm)"] -- "HTTPS POST + X-API-Key<br/>mỗi 5s" --> B["FastAPI Server (main.py)<br/>Lọc nhiễu 2 tầng · Auth · Routing"]
    B <--> C[("SQLite WAL<br/>stations · water_logs")]
    B <-- "Alternatives GeoJSON" --> D["OSRM Public API<br/>(OpenStreetMap)"]
    B <-- "REST API (Polling 8s)<br/>+ X-Admin-Token" --> E["Web Dashboard (index.html)<br/>Leaflet.js · Sparkline · Feed"]
    E <-- "Dự báo mưa 6h" --> F["Open-Meteo API"]
```

---

<a id="thuat-toan"></a>
## 🧠 Thuật toán cốt lõi

### 1. Bộ lọc chống nhiễu hai tầng (Telemetry Pipeline)

```mermaid
flowchart TD
    A["Gói tin mới (flood_depth d)"] --> B{"|d - median(5 log gần nhất)| > 40 cm?"}
    B -- "Có (Spike)" --> C["Trả IGNORED_SPIKE<br/>(Không ghi DB)"]
    B -- "Không" --> D{"Mức mới leo thang<br/>so với lần đo trước?"}
    D -- "Không / Hạ mức" --> E["Ghi DB & áp mức mới ngay"]
    D -- "Có" --> F{"Đủ 2 lần liên tiếp vượt<br/>ngưỡng + biên 2 cm?"}
    F -- "Có" --> G["Ghi DB & nâng mức cảnh báo"]
    F -- "Chưa đủ" --> H["Ghi DB & giữ mức cũ<br/>(chờ xác nhận)"]
```

### 2. Định tuyến thông minh né ngập (OSRM + Haversine)
1. Lọc các trạm đang `online` và ở mức `CRITICAL`.
2. Gán bán kính vùng cấm theo loại phương tiện (`50 m` / `70 m` / `90 m`).
3. Gọi bất đồng bộ OSRM (`alternatives=3`, `overview=full`, `geometries=geojson`).
4. Kiểm tra từng điểm tọa độ tuyến bằng khoảng cách **Haversine** với từng vùng ngập (`O(P × F)`, `< 1 ms`).
5. Trả về tuyến an toàn ngắn nhất; nếu mọi tuyến đều bị chặn, trả về tuyến ngắn nhất kèm `is_safe: false` và cảnh báo.

---

<a id="phan-cung"></a>
## 🔧 Phần cứng & Cấu hình trạm ESP32

### Danh mục linh kiện (ước tính ~380.000 VNĐ/trạm)

| Linh kiện | Thông số chính | Số lượng |
| :--- | :--- | :---: |
| **ESP32 Dev Module** | Vi điều khiển 32-bit lõi kép, tích hợp WiFi | 01 |
| **JSN-SR04T (RCWL-1655)** | Cảm biến siêu âm đầu dò chống nước IP68, tầm đo `20–400 cm` | 01 |
| **Nguồn 5V** | Adapter 5V hoặc mạch sạc + pin dự phòng | 01 |
| **Hộp bảo vệ & dây nối** | Bảo vệ khối mạch điện tử, kết nối đầu dò ra ngoài | 01 bộ |

### Sơ đồ đấu dây (Pinout)

| Chân JSN-SR04T | Chân ESP32 | Ghi chú |
| :---: | :---: | :--- |
| `VCC` | `5V / VIN` | Cấp nguồn 5V ổn định |
| `GND` | `GND` | Nối đất chung |
| `TRIG` | `GPIO 5` | Chân phát xung siêu âm |
| `ECHO` | `GPIO 18` | Chân nhận xung phản xạ |

### Hiệu chuẩn `CAL_FACTOR`
Một số lô mạch `RCWL-1655` bị lệch bộ chia xung nhịp 3× khiến khoảng cách đọc được chỉ bằng `1/3` giá trị thực:
- Đặt đầu dò vuông góc với mặt phẳng cố định cách đúng `100 cm`, mở Serial Monitor (`115200 baud`).
- Hiển thị `~100 cm` → giữ `CAL_FACTOR = 1.0`. Hiển thị `~33 cm` → đổi `CAL_FACTOR = 3.0`.

---

<a id="cau-truc"></a>
## 📂 Cấu trúc dự án

```text
Smart_Flood_Warning_System/
├── esp32_station/
│   └── esp32_station.ino        # Firmware ESP32 đọc JSN-SR04T, gửi HTTPS + X-API-Key
├── main.py                      # Backend FastAPI, lọc nhiễu 2 tầng, định tuyến OSRM, Auth & Simulator
├── index.html                   # Web Dashboard thời gian thực (Leaflet.js + Vanilla JS)
├── update_station_coords.py     # Tiện ích cập nhật tọa độ trạm trong SQLite
├── requirements.txt             # Thư viện Python phụ thuộc
├── Dockerfile                   # Đóng gói container cho Railway / Fly.io / VPS
├── render.yaml                  # Blueprint triển khai nhanh trên Render
├── .env.example                 # Mẫu biến môi trường (Admin password, Telemetry API key, DB path)
├── .gitignore                   # Loại trừ file bí mật, DB runtime và bản sketch dùng thật
└── README.md                    # Tài liệu dự án
```

> [!NOTE]
> Tệp cơ sở dữ liệu `flood_warning.db` sẽ được `main.py` tự động khởi tạo (chế độ WAL) kèm 4 trạm mẫu tại Đà Nẵng ngay trong lần chạy đầu tiên.

---

<a id="cai-dat"></a>
## 🚀 Cài đặt cục bộ & Triển khai Cloud

### 1. Chạy cục bộ (Local Development)

```bash
git clone https://github.com/iamtrungtran/SmartFloodWarningSystem.git
cd SmartFloodWarningSystem

python -m venv .venv
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

Truy cập:
- **Web Dashboard:** `http://127.0.0.1:8000`
- **Swagger UI:** `http://127.0.0.1:8000/docs`

*(Khi không đặt `ADMIN_PASSWORD` và `TELEMETRY_API_KEY`, server chạy ở chế độ dev mở để thử nghiệm nhanh).*

### 2. Triển khai Website thực tế (Render / Railway / Fly.io)

- **Cách nhanh nhất (Render Blueprint):** Kết nối repo GitHub trên [render.com](https://render.com) → chọn **New Blueprint**, Render sẽ tự đọc `render.yaml`, bật healthcheck `/health` và tự sinh sẵn `ADMIN_PASSWORD` cùng `TELEMETRY_API_KEY`.
- **Hoặc dùng Docker (Railway / Fly.io / VPS):** Build trực tiếp từ `Dockerfile` và cấu hình các biến môi trường theo mẫu `.env.example`:

| Biến môi trường | Ý nghĩa | Mặc định |
| :--- | :--- | :--- |
| `ADMIN_PASSWORD` | Mật khẩu mở khóa cấu hình trạm & Simulator trong mục **⚙️** | *(trống — không khóa)* |
| `TELEMETRY_API_KEY` | Khóa bảo mật cho trạm ESP32 gửi qua header `X-API-Key` | *(trống — không khóa)* |
| `DB_PATH` | Đường dẫn file SQLite (vd `/data/flood_warning.db` khi gắn Volume) | `flood_warning.db` |
| `ALLOWED_ORIGINS` | Danh sách domain CORS (phân cách bằng dấu phẩy) | `*` |
| `OFFLINE_TIMEOUT_SECONDS` | Thời gian chờ (giây) trước khi đánh dấu trạm `OFFLINE` | `300` |

### 3. Nạp firmware cho ESP32

1. Sao chép `esp32_station/esp32_station.ino` thành bản cục bộ (các file có tên chứa `Using Real` hoặc `Dont Upload` đã được `.gitignore` chặn đẩy lên GitHub).
2. Điền thông tin thực tế:
   ```cpp
   WiFiCred wifiList[] = {
     {"TEN_WIFI", "MAT_KHAU_WIFI"},
     {"TEN_HOTSPOT", "MAT_KHAU_HOTSPOT"}
   };
   const char* SERVER_URL = "https://<ten-app>.onrender.com/api/v1/telemetry";
   const char* API_KEY    = "<GIA_TRI_TELEMETRY_API_KEY>";
   const char* STATION_ID = "station_danang_01";
   ```
3. Chọn board **ESP32 Dev Module**, đúng cổng COM và nhấn **Upload**.

---

<a id="api"></a>
## 📡 Danh mục API

| Phương thức | Endpoint | Xác thực | Mô tả |
| :---: | :--- | :---: | :--- |
| `GET` | `/` | Công khai | Phục vụ giao diện Web Dashboard (`index.html`) |
| `GET` | `/health` | Công khai | Kiểm tra trạng thái máy chủ & kết nối SQLite |
| `GET` | `/api/v1/auth/status` | Công khai | Kiểm tra server có bật `ADMIN_PASSWORD` / `TELEMETRY_API_KEY` hay không |
| `POST` | `/api/v1/auth/verify` | `X-Admin-Token` | Xác thực mật khẩu Admin từ giao diện Dashboard |
| `POST` | `/api/v1/telemetry` | `X-API-Key` | Tiếp nhận gói tin từ trạm IoT (`station_id`, `water_level`, tùy chọn `battery_pct`) |
| `GET` | `/api/v1/stations/status` | Công khai | Trạng thái mới nhất, màu marker và tình trạng online/offline của tất cả trạm |
| `GET` | `/api/v1/stations/{station_id}/history` | Công khai | Lịch sử mực nước gần nhất cho biểu đồ sparkline |
| `PUT` | `/api/v1/stations/{station_id}/config` | `X-Admin-Token` | Hiệu chỉnh chiều cao lắp đặt & ngưỡng cảnh báo (tự tính lại lịch sử) |
| `POST` | `/api/v1/stations/reset-heights` | `X-Admin-Token` | Khôi phục chiều cao lắp đặt mặc định cho toàn bộ trạm ảo (`ST_01`–`ST_03`) |
| `POST` | `/api/v1/stations/{station_id}/config/reset` | `X-Admin-Token` | Khôi phục chiều cao mặc định cho một trạm ảo |
| `POST` | `/api/v1/routing` | Công khai | Định tuyến né ngập qua OSRM (`motorcycle` / `car` / `ambulance`) |
| `POST` | `/api/v1/simulator/start` | `X-Admin-Token` | Khởi động trình mô phỏng trạm ảo (`normal` / `rain` / `flood`) |
| `POST` | `/api/v1/simulator/stop` | `X-Admin-Token` | Dừng trình mô phỏng |
| `POST` | `/api/v1/simulator/reset` | `X-Admin-Token` | Dừng mô phỏng và xóa toàn bộ log mực nước của các trạm ảo |
| `GET` | `/api/v1/simulator/status` | Công khai | Kiểm tra trạng thái hiện tại của trình mô phỏng |

### Ví dụ payload Telemetry (`POST /api/v1/telemetry`)

```json
{
  "station_id": "station_danang_01",
  "water_level": 42.5
}
```

---

<a id="ket-qua"></a>
## 📊 Kết quả kiểm thử & Đánh giá

### 1. Hiệu quả thuật toán chống nhiễu hai tầng (Monte-Carlo: 300 lượt × 600 gói tin)

| Kịch bản nhiễu | Không lọc | Chỉ lọc Spike (Tầng 1) | Hai tầng đầy đủ |
| :--- | ---: | ---: | ---: |
| Nền tĩnh `12 cm` + nhiễu Gauss (σ = 1,2) *(cảnh báo giả/lượt)* | `0` | `0` | `0` |
| Nền tĩnh + `3%` gói spike lệch `35–70 cm` *(cảnh báo giả/lượt)* | `17,3` | `8,7` | **`0,2`** (-98,8%) |
| Dao động sát ngưỡng `19 cm ± 1,6 cm` — flapping *(lần bật-tắt/lượt)* | `117,2` | `117,2` | **`1,0`** (-99,1%) |
| Ngập thật (dâng `0,8 cm`/gói từ gói 100) *(gói phát hiện)* | `~116` | `~116` | **`~120`** (+4 gói / ~20s) |

### 2. Kiểm chứng thực tế & Định tuyến
- **Sai số đo thực địa của cảm biến:** ~2% (khoảng cách chuẩn `32 cm` đo được `32,7 cm`).
- **Độ trễ hiển thị đầu-cuối:** `< 8 giây` từ trạm đo qua máy chủ lên bản đồ Web.
- **Định tuyến OSRM:** Tuyến mẫu `1.564,3 m` với `50` điểm hình học GeoJSON, thời gian kiểm tra né vùng cấm `< 1 ms`.

---

<a id="cong-nghe"></a>
## 🛠️ Công nghệ sử dụng

- **Phần cứng & Firmware:** ESP32, JSN-SR04T (RCWL-1655), Arduino C++ (`WiFi.h`, `WiFiClientSecure.h`, `HTTPClient.h`)
- **Backend:** Python, FastAPI, Uvicorn, Pydantic, HTTPX, SQLite (WAL mode)
- **Frontend:** HTML5, CSS3, Vanilla JavaScript, Leaflet.js 1.9.4
- **Dữ liệu mở & Dịch vụ:** OpenStreetMap, OSRM (Open Source Routing Machine), Open-Meteo Weather API

---

<a id="ban-quyen"></a>
## 📄 Bản quyền & Giấy phép

Copyright © 2026 **Smart Flood Warning & Safe Routing System**.

Dự án được phát hành theo giấy phép **MIT License**.
- Dữ liệu bản đồ nền thuộc về [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL).
- Dịch vụ định tuyến sử dụng [OSRM (Open Source Routing Machine)](https://project-osrm.org/).
- Dữ liệu dự báo thời tiết cung cấp bởi [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
