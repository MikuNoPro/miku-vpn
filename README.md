# ⚡ Miku VPN (GEI VPN) v1.0.1 — Mở chặn Steam Store & Giữ Ping Game < 75ms

Ứng dụng Windows Desktop với giao diện nền **ROG × Hatsune Miku** (làm mờ kính tương thích), được thiết kế riêng cho game thủ tại Việt Nam:

## Tính năng nổi bật (v1.0.1)
1. **Mở chặn Steam Store & Steam Community mọi lúc (Không cần server VPN trả phí):**
   - **DNS-over-HTTPS (DoH) + Pre-warm Cache:** Kết nối trực tiếp qua IP (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`) và nạp sẵn cache tên miền Steam/CDN (0ms trễ DNS).
   - **TLS ClientHello 2-Record SNI Split (0ms sleep) + Multi-IP Racing:** Tự động đua kết nối tới IP CDN nhanh nhất và vượt tường lửa DPI của nhà mạng (VNPT / Viettel / FPT).
   - Tự động cấu hình Windows System Proxy / PAC thông minh và **tự khôi phục Proxy gốc** khi tắt app.

2. **Giữ Ping Game dưới 75ms & Tối ưu Loading Game:**
   - **Chế độ DPI Bypass + DoH (Mặc định):** PAC thông minh chỉ định tuyến Steam Store/Web qua lõi vượt chặn; lưu lượng game & tải game (`steamcontent.com`, `valve.net`) đi thẳng mạng gốc (**0ms độ trễ cộng thêm**).
   - **Tab `🚀 Tối ưu Game`:** Tối ưu 1 chạm — tắt Nagle (`TCPNoDelay=1`), tắt `NetworkThrottlingIndex`, đặt DNS Gaming `1.1.1.1 / 8.8.8.8`, bật chế độ nguồn High Performance và tăng ưu tiên CPU cho game đang chạy.
   - **Chế độ Full-Tunnel Gaming (<75ms):** Hỗ trợ tải 1 chạm lõi `sing-box` và nhập link `vless://`, `wireguard://`, `ss://`.
   - **Biểu đồ Ping thực tế (Realtime):** Đo liên tục Ping, Jitter, Packet Loss tới cụm VN/Singapore/Hong Kong/Japan với đường mốc **75ms**.

## Cách tải & chạy nhanh
- **Bản chạy ngay (.exe):** Tải `GEI_VPN_v1.0.1.exe` trong mục **Releases** và bấm đúp để chạy (không cần cài Python).
- **Chạy từ mã nguồn:**
  ```powershell
  pip install -r requirements.txt
  python main.py
  ```
