/*
 * Trạm đo mực nước - ESP32 + JSN-SR04T (RCWL-1655)
 *
 * Luồng hoạt động:
 *   1. Đo 5 lần bằng siêu âm, lấy median (loại nhiễu đơn lẻ)
 *   2. Hiệu chuẩn hệ số mạch RCWL-1655 (chia CAL_FACTOR)
 *   3. Gửi HTTP POST JSON tới FastAPI /api/v1/telemetry mỗi 5 giây
 *
 * Contract backend (bắt buộc, không đổi):
 *   {"station_id": "<string>", "water_level": <float>}   // water_level = khoảng cách cm
 *
 * Cấu hình: sửa các hằng số ở mục "CẤU HÌNH" bên dưới.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>

// ═══════════════════ CẤU HÌNH ═══════════════════
// Danh sách WiFi (ưu tiên theo thứ tự, kết nối mạng nào thấy trước)
struct WiFiCred { const char* ssid; const char* password; };
WiFiCred wifiList[] = {
  {"YOUR_WIFI_SSID", "YOUR_WIFI_PASSWORD"},          // <-- WiFi chính (mạng LAN cục bộ)
  {"YOUR_HOTSPOT_SSID", "YOUR_HOTSPOT_PASSWORD"}     // <-- (tùy chọn) Hotspot dự phòng
};
const int WIFI_COUNT = sizeof(wifiList) / sizeof(wifiList[0]);

// URL máy chủ FastAPI (hỗ trợ cả HTTPS trên cloud lẫn HTTP trong mạng LAN).
// - Deploy trên Render / Railway / Fly.io: "https://<ten-app>.onrender.com/api/v1/telemetry"
// - Chạy thử trong mạng LAN: "http://<IP_LAN>:8000/api/v1/telemetry"
const char* SERVER_URL = "https://YOUR_APP_DOMAIN/api/v1/telemetry";  // <-- Thay bằng domain website thật

// API Key trùng khớp với biến môi trường TELEMETRY_API_KEY trên server.
// Để trống ("") nếu server chạy cục bộ không bật xác thực.
const char* API_KEY    = "YOUR_TELEMETRY_API_KEY";

const char* STATION_ID = "station_danang_01";        // <-- sửa theo trạm của bạn

// ═══════════════════ PHẦN CỨNG ═══════════════════
const int TRIG_PIN = 5;
const int ECHO_PIN = 18;

// ═══════════════════ HIỆU CHUẨN ═══════════════════
// Module RCWL-1655 đang dùng đã kiểm tra thực tế: KHÔNG lệch clock 3x.
//   Tường cách đầu dò 32 cm -> pulseIn = 1908 us -> 1908*0.0343/2 = 32.7 cm  [OK]
// => CAL_FACTOR = 1.0
//
// Nếu đổi sang module RCWL-1655 khác (loại lệch clock 3x) thì số đo sẽ ra ~1/3
// giá trị thật -> khi đó đặt lại CAL_FACTOR = 3.0.
//
// HIỆU CHUẨN LẠI BẤT CỨ LÚC NÀO: đặt tường phẳng cách mặt phát sóng đúng 100 cm,
// xem số Serial. Ra ~100 cm -> giữ 1.0. Ra ~33 cm -> đổi thành 3.0.
const float CAL_FACTOR = 1.0;

// ═══════════════════ THAM SỐ ĐO ═══════════════════
const int   SAMPLE_COUNT       = 5;      // số lần đo lấy median
const int   SAMPLE_GAP_MS      = 60;     // nghỉ giữa 2 lần đo (tránh echo sót)
const float DIST_MIN_CM        = 20.0;   // vùng mù RCWL-1655
const float DIST_MAX_CM        = 400.0;  // tầm đo tối đa
const unsigned long SEND_INTERVAL_MS = 5000;  // chu kỳ gửi về server
const unsigned long WIFI_RETRY_MS    = 10000; // thử lại WiFi nếu mất kết nối

// ═══════════════════ BIẾN TOÀN CỤC ═══════════════════
unsigned long lastSendMs = 0;
unsigned long lastWifiAttemptMs = 0;

// ═══════════════════ ĐO + LỌC NHIỄU ═══════════════════
float readSingleDistance() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  long duration = pulseIn(ECHO_PIN, HIGH, 40000);  // timeout 40ms
  if (duration <= 0) return -1.0;

  float distance = ((duration * 0.0343) / 2.0) / CAL_FACTOR;
  if (distance < DIST_MIN_CM || distance > DIST_MAX_CM) return -1.0;
  return distance;
}

// Median filter: đo nhiều lần, lấy giá trị giữa → loại gói nhiễu đơn lẻ
float readFilteredDistance() {
  float samples[SAMPLE_COUNT];
  int valid = 0;

  for (int i = 0; i < SAMPLE_COUNT; i++) {
    float d = readSingleDistance();
    if (d > 0) samples[valid++] = d;
    delay(SAMPLE_GAP_MS);
  }

  if (valid == 0) return -1.0;  // mất tín hiệu hoàn toàn

  // Sắp xếp nổi bọt (mảng nhỏ, không cần qsort)
  for (int i = 0; i < valid - 1; i++) {
    for (int j = i + 1; j < valid; j++) {
      if (samples[j] < samples[i]) {
        float t = samples[i]; samples[i] = samples[j]; samples[j] = t;
      }
    }
  }
  return samples[valid / 2];
}

// ═══════════════════ GỬI DỮ LIỆU ═══════════════════
void sendTelemetry(float distance_cm) {
  HTTPClient http;
  WiFiClientSecure secureClient;
  String url = String(SERVER_URL);

  bool okBegin = false;
  if (url.startsWith("https://")) {
    // Bỏ qua kiểm tra Root CA để tránh lỗi hết hạn chứng chỉ khi triển khai dài ngày trên ESP32
    secureClient.setInsecure();
    okBegin = http.begin(secureClient, url);
  } else {
    okBegin = http.begin(url);
  }

  if (!okBegin) {
    Serial.println("✗ Không khởi tạo được kết nối HTTP/HTTPS");
    return;
  }

  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.addHeader("Content-Type", "application/json");
  if (strlen(API_KEY) > 0) {
    http.addHeader("X-API-Key", API_KEY);
  }
  http.setTimeout(8000);

  String payload = String("{\"station_id\":\"") + STATION_ID +
                   "\",\"water_level\":" + String(distance_cm, 1) + "}";

  int httpCode = http.POST(payload);
  if (httpCode == 200) {
    Serial.print("✓ Gửi OK: ");
    Serial.print(distance_cm, 1);
    Serial.print(" cm  |  Server: ");
    Serial.println(http.getString());
  } else {
    Serial.print("✗ Lỗi gửi: HTTP ");
    Serial.print(httpCode);
    if (httpCode > 0) {
      Serial.print(" | ");
      Serial.println(http.getString());
    } else {
      Serial.println();
    }
  }
  http.end();
}

// ═══════════════════ WIFI ═══════════════════
void ensureWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiAttemptMs < WIFI_RETRY_MS) return;
  lastWifiAttemptMs = millis();

  Serial.println("Quét WiFi khả dụng...");
  int n = WiFi.scanNetworks();

  // Tìm mạng nào trong danh sách wifiList[] có tín hiệu
  for (int i = 0; i < WIFI_COUNT; i++) {
    for (int j = 0; j < n; j++) {
      if (WiFi.SSID(j) == wifiList[i].ssid) {
        Serial.print("Kết nối tới: ");
        Serial.print(wifiList[i].ssid);
        Serial.print(" ");

        WiFi.begin(wifiList[i].ssid, wifiList[i].password);
        int tries = 0;
        while (WiFi.status() != WL_CONNECTED && tries < 15) {
          delay(500);
          Serial.print(".");
          tries++;
        }
        if (WiFi.status() == WL_CONNECTED) {
          Serial.print("\n✓ WiFi OK, IP: ");
          Serial.println(WiFi.localIP());
          return;
        } else {
          Serial.println(" ✗ Thất bại");
          WiFi.disconnect();
        }
      }
    }
  }
  Serial.println("✗ Không tìm thấy WiFi nào trong danh sách, sẽ thử lại...");
}

// ═══════════════════ MAIN ═══════════════════
void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);

  Serial.println("\n--- Trạm đo mực nước ESP32 + RCWL-1655 ---");
  Serial.print("station_id: "); Serial.println(STATION_ID);

  ensureWiFi();
}

void loop() {
  ensureWiFi();

  unsigned long now = millis();
  if (now - lastSendMs >= SEND_INTERVAL_MS) {
    lastSendMs = now;

    float distance = readFilteredDistance();

    if (distance > 0) {
      Serial.print("Khoảng cách (median 5 lần): ");
      Serial.print(distance, 1);
      Serial.println(" cm");

      if (WiFi.status() == WL_CONNECTED) {
        sendTelemetry(distance);
      } else {
        Serial.println("⚠ Có dữ liệu nhưng chưa gửi được (chưa có WiFi)");
      }
    } else {
      Serial.println("✗ Không đo được (ngoài tầm / mất echo / vùng mù)");
      // Lưu ý: nếu nước dâng cao hơn DIST_MIN_CM, cảm biến vào vùng mù
      // → backend sẽ đánh dấu trạm offline sau timeout, không gửi số liệu ảo.
    }
  }

  delay(50);
}
