#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>

// Cấu hình WiFi (ưu tiên theo thứ tự)
struct WiFiCred { const char* ssid; const char* password; };
WiFiCred wifiList[] = {
  {"YOUR_WIFI_SSID", "YOUR_WIFI_PASSWORD"},
  {"YOUR_HOTSPOT_SSID", "YOUR_HOTSPOT_PASSWORD"}
};
const int WIFI_COUNT = sizeof(wifiList) / sizeof(wifiList[0]);

// Cấu hình API
const char* SERVER_URL = "https://YOUR_APP_DOMAIN/api/v1/telemetry";
const char* API_KEY    = "YOUR_TELEMETRY_API_KEY";
const char* STATION_ID = "station_danang_01";

// Phần cứng & hiệu chuẩn (đổi CAL_FACTOR = 3.0 nếu lô RCWL-1655 bị lệch clock 3x)
const int   TRIG_PIN   = 5;
const int   ECHO_PIN   = 18;
const float CAL_FACTOR = 1.0;

const int           SAMPLE_COUNT     = 5;
const int           SAMPLE_GAP_MS    = 60;
const float         DIST_MIN_CM      = 20.0;   // Vùng mù RCWL-1655
const float         DIST_MAX_CM      = 400.0;
const unsigned long SEND_INTERVAL_MS = 5000;
const unsigned long WIFI_RETRY_MS    = 10000;

unsigned long lastSendMs = 0;
unsigned long lastWifiAttemptMs = 0;

float readSingleDistance() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  long duration = pulseIn(ECHO_PIN, HIGH, 40000);
  if (duration <= 0) return -1.0;

  float distance = ((duration * 0.0343) / 2.0) / CAL_FACTOR;
  if (distance < DIST_MIN_CM || distance > DIST_MAX_CM) return -1.0;
  return distance;
}

float readFilteredDistance() {
  float samples[SAMPLE_COUNT];
  int valid = 0;

  for (int i = 0; i < SAMPLE_COUNT; i++) {
    float d = readSingleDistance();
    if (d > 0) samples[valid++] = d;
    delay(SAMPLE_GAP_MS);
  }

  if (valid == 0) return -1.0;

  for (int i = 0; i < valid - 1; i++) {
    for (int j = i + 1; j < valid; j++) {
      if (samples[j] < samples[i]) {
        float t = samples[i]; samples[i] = samples[j]; samples[j] = t;
      }
    }
  }
  return samples[valid / 2];
}

void sendTelemetry(float distance_cm) {
  HTTPClient http;
  WiFiClientSecure secureClient;
  String url = String(SERVER_URL);

  bool okBegin = false;
  if (url.startsWith("https://")) {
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

void ensureWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiAttemptMs < WIFI_RETRY_MS) return;
  lastWifiAttemptMs = millis();

  Serial.println("Quét WiFi khả dụng...");
  int n = WiFi.scanNetworks();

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
    }
  }

  delay(50);
}
