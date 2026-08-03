import pandas as pd
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine, text
from sqlalchemy.types import NVARCHAR
import urllib.parse
import time
import re
import json 

try:
    from playwright_stealth import stealth_sync
except ImportError:
    print("⚠️ Cảnh báo: Phiên bản playwright-stealth bị lỗi hoặc quá cũ. Tạm bỏ qua chế độ stealth...")
    def stealth_sync(page):
        pass

# ==================== ĐỌC CẤU HÌNH TỪ UI ====================
try:
    with open('config.json', 'r', encoding='utf-8') as f:
        config = json.load(f)
    DB_CONFIG = config['DB_CONFIG']
    
    # Ép kiểu và làm sạch: Xóa bỏ các chuỗi rỗng hoặc chỉ có khoảng trắng để tránh lỗi logic
    EXCLUDE_LIST = [x.strip() for x in config.get('EXCLUDE_LIST', []) if x.strip()]
    TARGET_KEYWORDS = [x.strip() for x in config.get('TARGET_KEYWORDS', []) if x.strip()]
    TARGET_URL = config.get('TARGET_URL', 'https://dongnaitw.com/vi/hoi-vien')
    
except FileNotFoundError:
    print("❌ Lỗi: Không tìm thấy file config.json! Vui lòng chạy giao diện ui_app.py trước.")
    exit()
# ============================================================

def get_db_engine():
    conn_str = (
        f"DRIVER={{{DB_CONFIG['driver']}}};"
        f"SERVER={DB_CONFIG['server']};"
        f"DATABASE={DB_CONFIG['database']};"
        "Trusted_Connection=yes;"
        "TrustServerCertificate=yes;"
    )
    quoted_conn_str = urllib.parse.quote_plus(conn_str)
    return create_engine(f"mssql+pyodbc:///?odbc_connect={quoted_conn_str}", fast_executemany=True)

def extract_field_value(page, label_text):
    js_code = """
    (labelText) => {
        let searchLabel = labelText.toLowerCase().trim();
        let labels = Array.from(document.querySelectorAll('.detail-item span, .detail-item label'));
        let targetLabel = labels.find(el => el.textContent.toLowerCase().trim().includes(searchLabel));
        
        if (targetLabel) {
            let parent = targetLabel.parentElement;
            
            let containDiv = parent.querySelector('.detail-item--contain');
            if (containDiv) {
                return containDiv.textContent.trim();
            }
            
            let inputEl = parent.querySelector('input, textarea');
            if (inputEl) {
                return inputEl.value.trim();
            }
            
            let sibling = targetLabel.nextElementSibling;
            if (sibling) {
                return sibling.textContent.trim();
            }
        }
        return "";
    }
    """
    try:
        val = page.evaluate(js_code, label_text)
        return str(val).strip() if val else ""
    except Exception:
        return ""
    
def scrape_dongnaitw_data():
    print("🚀 Khởi chạy trình thu thập dữ liệu dongnaitw.com...")
    engine = get_db_engine()

    try:
        with engine.begin() as conn:
            create_table_sql = f"""
            SET NOCOUNT ON;
            IF NOT EXISTS (SELECT * FROM sys.objects WHERE object_id = OBJECT_ID(N'[dbo].[{DB_CONFIG['table']}]') AND type in (N'U'))
            BEGIN
                CREATE TABLE [dbo].[{DB_CONFIG['table']}] (
                    [id] INT IDENTITY(1,1) PRIMARY KEY,
                    [ten_cong_ty] NVARCHAR(MAX),
                    [ma_so_thue] NVARCHAR(100),
                    [dia_chi] NVARCHAR(MAX),
                    [nguoi_dai_dien] NVARCHAR(MAX),
                    [facebook] NVARCHAR(MAX),
                    [link_chi_tiet] NVARCHAR(MAX),
                    [nganh_nghe] NVARCHAR(MAX),
                    [so_dien_thoai] NVARCHAR(255),
                    [emails] NVARCHAR(255),
                    [website] NVARCHAR(MAX)
                )
            END
            """
            conn.execute(text(create_table_sql))
    except Exception as e:
        print(f"⚠️ Lỗi Database: {e}")

    # ================= CẬP NHẬT: TẢI THÊM TÊN CÔNG TY ĐỂ CHỐNG TRÙNG LẶP =================
    existing_mst = set()
    existing_names = set() 
    try:
        with engine.connect() as conn:
            result = conn.execute(text(f"SELECT ma_so_thue, ten_cong_ty FROM {DB_CONFIG['table']}"))
            for row in result:
                if row[0]: existing_mst.add(str(row[0]).strip())
                if row[1]: existing_names.add(str(row[1]).strip().lower()) # Lưu tên viết thường
        print(f"🔄 Đã tải {len(existing_mst)} MST và {len(existing_names)} Tên công ty từ database để chống trùng lặp.")
    except Exception:
        pass

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36")
        
        page = context.new_page()
        stealth_sync(page)
        
        try:
            print(f"🌐 Đang truy cập: {TARGET_URL}")
            page.goto(TARGET_URL, timeout=60000)
            time.sleep(3)

            industry_options = page.locator('#searchIndustry-page option').all()
            industries_to_scrape = []
            
            for opt in industry_options:
                val = opt.get_attribute('value')
                text_name = opt.inner_text().strip()
                if val and val != "":
                    if len(TARGET_KEYWORDS) > 0:
                        is_match = any(keyword.lower() in text_name.lower() for keyword in TARGET_KEYWORDS)
                        if not is_match:
                            continue 
                            
                    industries_to_scrape.append({"value": val, "name": text_name})
                    
            if len(TARGET_KEYWORDS) == 0:
                print(f"📂 [KHÔNG NHẬP TỪ KHÓA] Đã lấy toàn bộ {len(industries_to_scrape)} ngành nghề để quét.")
            else:
                print(f"📂 Tìm thấy {len(industries_to_scrape)} ngành nghề khớp với yêu cầu để quét.")

            for industry in industries_to_scrape:
                print(f"\n=======================================================")
                print(f"👉 Đang chọn ngành: {industry['name']}")
                
                page.locator('#searchIndustry-page').select_option(value=industry['value'])
                page.locator('#searchIndustry-page').dispatch_event('change') 
                time.sleep(4) 
                
                all_detail_links = []
                
                while True:
                    links = page.locator('a').all()
                    for link in links:
                        try:
                            href = link.get_attribute('href')
                            if href and 'user=DN' in href:
                                user_id_match = re.search(r'user=(DN\d+)', href)
                                if user_id_match:
                                    full_url = f"https://dongnaitw.com/vi/thong-tin?user={user_id_match.group(1)}"
                                    if full_url not in all_detail_links:
                                        all_detail_links.append(full_url)
                        except:
                            pass
                    
                    try:
                        page_text = page.inner_text('body')
                        dn_codes = set(re.findall(r'DN\d{3,6}', page_text))
                        for code in dn_codes:
                            full_url = f"https://dongnaitw.com/vi/thong-tin?user={code}"
                            if full_url not in all_detail_links:
                                all_detail_links.append(full_url)
                    except:
                        pass
                    
                    next_btn = page.locator('.pagination .next:not(.disabled) a, a[aria-label="Next"], a:has-text("»")').first
                    if next_btn.count() > 0 and next_btn.is_visible():
                        print("    Chuyển sang trang danh sách tiếp theo...")
                        next_btn.click()
                        time.sleep(3)
                    else:
                        break
                        
                print(f"    ✅ Tìm thấy {len(all_detail_links)} công ty trong ngành này.")
                if not all_detail_links:
                    continue

                page_detail = context.new_page()
                
                for detail_url in all_detail_links:
                    try:
                        page_detail.goto(detail_url, timeout=30000)
                        page_detail.wait_for_selector('input, .detail-item', timeout=10000)
                        time.sleep(1)
                        
                        ten_cong_ty = extract_field_value(page_detail, "Tên Công Ty")
                        
                        if not ten_cong_ty:
                            print(f"    ⚠️ Cảnh báo: Không trích xuất được Tên Công Ty tại link {detail_url}")
                            continue

                        # ================= CẬP NHẬT: KIỂM TRA TRÙNG LẶP TÊN CÔNG TY =================
                        ten_cong_ty_lower = ten_cong_ty.strip().lower()
                        if ten_cong_ty_lower in existing_names:
                            print(f"    ⏭️ Bỏ qua (Trùng Tên Công Ty đã có): {ten_cong_ty}")
                            continue
                            
                        if any(comp in ten_cong_ty.lower() for comp in EXCLUDE_LIST):
                            continue
                            
                        dia_chi = extract_field_value(page_detail, "Địa Chỉ")
                        mst = extract_field_value(page_detail, "Mã Số Thuế")
                        sdt = extract_field_value(page_detail, "Số Điện Thoại")
                        hotline = extract_field_value(page_detail, "Hotline")
                        email = extract_field_value(page_detail, "Email")
                        nganh_nghe = extract_field_value(page_detail, "Nghành Nghề") 
                        if not nganh_nghe: nganh_nghe = extract_field_value(page_detail, "Ngành Nghề")
                        website = extract_field_value(page_detail, "Website")
                        facebook = extract_field_value(page_detail, "Facebook")
                        dai_dien = extract_field_value(page_detail, "Đại Diện Công Ty")
                        
                        if mst and mst in existing_mst:
                            print(f"    ⏭️ Bỏ qua (Trùng MST đã có): {ten_cong_ty} - MST: {mst}")
                            continue

                        so_dien_thoai_full = sdt
                        if hotline:
                            so_dien_thoai_full = f"{sdt} - Hotline: {hotline}" if sdt else hotline
                        
                        data_row = {
                            "ten_cong_ty": ten_cong_ty,
                            "ma_so_thue": mst,
                            "dia_chi": dia_chi,
                            "nguoi_dai_dien": dai_dien,
                            "facebook": facebook,
                            "link_chi_tiet": detail_url,
                            "nganh_nghe": nganh_nghe if nganh_nghe else industry['name'],
                            "so_dien_thoai": so_dien_thoai_full,
                            "emails": email,
                            "website": website
                        }
                        
                        df = pd.DataFrame([data_row])
                        
                        df = df.astype(str).replace('nan', '') 
                        dtypes = {col: NVARCHAR for col in df.columns}
                        
                        try:
                            df.to_sql(name=DB_CONFIG['table'], con=engine, if_exists='append', index=False, dtype=dtypes)
                            
                            # Thêm vào bộ nhớ đệm sau khi lưu thành công để các trang sau không cào lại
                            if mst: existing_mst.add(mst)
                            existing_names.add(ten_cong_ty_lower) 
                            
                            print(f"    💾 Đã lưu DB thành công: {ten_cong_ty}")
                        except Exception as db_e:
                            print(f"    ❌ LỖI LƯU DATABASE ({ten_cong_ty}): {db_e}")
                        
                    except Exception as e:
                        print(f"    ⚠️ Lỗi khi cào link {detail_url}: {e}")
                        
                page_detail.close()

        except Exception as e:
            print(f"❌ Đã xảy ra lỗi tổng: {e}")
        finally:
            browser.close()
            print("\n" + "="*50)
            print("🏁 Nhiệm vụ hoàn thành!")
            print("="*50)

if __name__ == "__main__":
    scrape_dongnaitw_data()