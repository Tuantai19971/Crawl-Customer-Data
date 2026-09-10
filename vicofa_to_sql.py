import pandas as pd
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine, text, Integer
from sqlalchemy.types import NVARCHAR
import urllib.parse
import time
import re
import json
from deep_translator import GoogleTranslator

try:
    from playwright_stealth import stealth_sync
except ImportError:
    print("⚠️ Cảnh báo: Phiên bản playwright-stealth bị lỗi hoặc quá cũ. Tạm bỏ qua chế độ stealth...")
    def stealth_sync(page):
        pass

# ==================== ĐỌC CẤU HÌNH TỪ UI / JSON ====================
try:
    with open('config.json', 'r', encoding='utf-8') as f:
        config = json.load(f)
    DB_CONFIG = config['DB_CONFIG']
    
    EXCLUDE_LIST = [x.strip().lower() for x in config.get('EXCLUDE_LIST', []) if x.strip()]
    TARGET_KEYWORDS = [x.strip().lower() for x in config.get('TARGET_KEYWORDS', []) if x.strip()]
    TARGET_URL = config.get('TARGET_URL', '')
    
except FileNotFoundError:
    print("❌ Lỗi: Không tìm thấy file config.json!")
    exit()
# ====================================================================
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

def translate_zh_to_vi(text_to_translate):
    if not text_to_translate or text_to_translate.strip() == "":
        return text_to_translate
    for attempt in range(3):
        try:
            translated = GoogleTranslator(source='auto', target='vi').translate(text_to_translate)
            if translated and "No translation was found" not in translated:
                return translated
        except Exception:
            time.sleep(1)
    return text_to_translate

def get_detail_field(page, label, is_link=False):
    """ Hàm bóc tách MỀM DẺO: Đã cập nhật Stop Labels chuyên biệt cho VDA """
    try:
        locators = page.get_by_text(label)
        count = locators.count()
        if count == 0: return ""
            
        stop_labels = ["Tên doanh nghiệp", "Mã số doanh nghiệp", "Địa chỉ", "Điện thoại", "Fax", "Email", "Website", "Ngành nghề kinh doanh", "Tên Công ty viết"]
        
        for i in range(count):
            label_loc = locators.nth(i)
            if "liên quan" in label_loc.inner_text().lower(): continue

            valid_link = ""
            if is_link:
                for loc in [label_loc, label_loc.locator('xpath=following-sibling::*').first, label_loc.locator('xpath=..').first, label_loc.locator('xpath=../..').first]:
                    if loc.count() > 0 and loc.locator('a').count() > 0:
                        for a in loc.locator('a').all():
                            href = a.get_attribute('href')
                            if href and not href.startswith('javascript') and 'vda.org.vn' not in href and 'mailto' not in href: 
                                valid_link = href.strip()
                                break
                    if valid_link: break
            
            if valid_link: return valid_link

            for level in ['xpath=..', 'xpath=../..', 'xpath=../../..']:
                parent = label_loc.locator(level).first
                if parent.count() > 0:
                    text_block = parent.inner_text().strip()
                    lines = [line.strip() for line in text_block.split('\n') if line.strip()]
                    
                    capturing = False
                    captured_text = []
                    
                    for line in lines:
                        if label.lower() in line.lower() and not capturing:
                            capturing = True
                            parts = re.split(re.escape(label) + r'[:\s\-\xa0]*', line, maxsplit=1, flags=re.IGNORECASE)
                            if len(parts) > 1:
                                val = parts[1].strip()
                                if val and val.lower() != "liên hệ":
                                    captured_text.append(val)
                        elif capturing:
                            if any(sl.lower() in line.lower() for sl in stop_labels if sl.lower() != label.lower()): break
                            if line.lower() != "liên hệ": captured_text.append(line)
                                
                    if captured_text:
                        final_val = ", ".join(captured_text)
                        
                        # CHẶN ĐỨNG RÁC FOOTER CỦA VDA (Thêm các từ khóa từ hình ảnh của bạn)
                        footer_junk = ["info@vda.org.vn", "vda@vda.org.vn", "vanphong@vda.org.vn", "hangdk@yahoo.com", "bản quyền", "hiệp hội sữa", "0904329955", "233.6079", "vda.org.vn"]
                        if any(junk.lower() in final_val.lower() for junk in footer_junk): return ""
                        
                        if len(final_val) < 500: return final_val
    except Exception: pass
    return ""

def scrape_vwsa_data():
    print(f"🚀 Khởi chạy trình thu thập dữ liệu Hội Cấp thoát nước (VWSA): {TARGET_URL}...")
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
                    [industry] NVARCHAR(MAX),
                    [so_dien_thoai] NVARCHAR(255),
                    [emails] NVARCHAR(255),
                    [website] NVARCHAR(MAX),
                    [trang_thai] INT DEFAULT 1,
                    [da_quet_deep] INT DEFAULT 0
                )
            END
            """
            conn.execute(text(create_table_sql))
    except Exception as e:
        print(f"⚠️ Lỗi Database: {e}")

    existing_names = set() 
    try:
        with engine.connect() as conn:
            result = conn.execute(text(f"SELECT ten_cong_ty FROM {DB_CONFIG['table']}"))
            for row in result:
                if row[0]: existing_names.add(str(row[0]).strip().lower())
        print(f"🔄 Đã tải {len(existing_names)} công ty từ DB để chống trùng lặp.")
    except Exception:
        pass

    email_regex = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False) 
        context = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36")
        page = context.new_page()
        stealth_sync(page)
        
        try:
            print("\n=======================================================")
            print(f"👉 BẮT ĐẦU QUÉT DANH SÁCH HỘI VIÊN VWSA TOÀN TẬP")
            
            current_url = TARGET_URL
            page_number = 1
            
            while True:
                print(f"\n📄 Đang quét trang {page_number} ({current_url})...")
                
                page.goto(current_url, timeout=60000)
                page.wait_for_load_state('domcontentloaded')
                time.sleep(3)
                
                try:
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    time.sleep(2)
                    page.evaluate("window.scrollTo(0, 0)")
                    time.sleep(1)
                except: pass

                cards = page.locator('a').all()
                company_links = []
                
                for card in cards:
                    try:
                        href = card.get_attribute('href')
                        if not href: continue
                        
                        if '/member/' in href.lower():
                            clean_url = href if href.startswith('http') else urllib.parse.urljoin('https://vwsa.org.vn', href)
                            if clean_url not in company_links:
                                company_links.append(clean_url)
                    except: pass

                if not company_links:
                    print("    ⚠️ Không tìm thấy hội viên nào trên trang này.")
                    break
                    
                print(f"    🎯 Gom được {len(company_links)} link công ty. Bắt đầu trích xuất...")

                # ================= BƯỚC 3: QUÉT TRANG CHI TIẾT CÔNG TY =================
                for comp_url in company_links:
                    # Tạo Tab mới sạch sẽ cho mỗi công ty
                    detail_page = context.new_page()
                    try:
                        detail_page.goto(comp_url, timeout=40000)
                        
                        # ⏳ Thêm thời gian trễ chống sập mạng
                        time.sleep(2.5) 
                        
                        content_loc = detail_page.locator('.detail-content, article, main, .post-content').first
                        if content_loc.count() > 0 and len(content_loc.inner_text().strip()) > 20:
                            body_text = content_loc.inner_text()
                            heading_loc = content_loc.locator('h1, h2, .detail-title').first
                        else:
                            body_text = detail_page.locator('body').inner_text()
                            heading_loc = detail_page.locator('h1').first

                        body_text = body_text.replace('\xa0', ' ').replace('\u200b', '')

                        # =================================================================
                        # CỨU HỘ 3 LỚP TÌM TÊN CÔNG TY
                        # =================================================================
                        ten_cong_ty = ""
                        
                        # Lớp 1: Tìm theo nhãn
                        name_match = re.search(r'Tên\s*đơn\s*vị\s*[:\-]\s*([^\n]+)', body_text, re.IGNORECASE)
                        if name_match:
                            ten_cong_ty = name_match.group(1).strip()
                            
                        # Lớp 2: Tìm theo thẻ H1
                        if not ten_cong_ty and heading_loc.count() > 0:
                            ten_cong_ty = heading_loc.inner_text().strip()
                            
                        # Lớp 3 (VŨ KHÍ MỚI): Bắt thẳng thẻ <title> của tab trình duyệt
                        if not ten_cong_ty:
                            page_title = detail_page.title()
                            if page_title:
                                # Xóa phần râu ria như " - Hội Cấp Thoát Nước Việt Nam"
                                ten_cong_ty = re.split(r'\s*[-|]\s*', page_title)[0].strip()

                        if not ten_cong_ty:
                            print(f"    ⚠️ Bỏ qua: Trang bị rỗng hoặc lỗi kết nối -> {comp_url}")
                            continue

                        if any(ex in ten_cong_ty.lower() for ex in EXCLUDE_LIST):
                            print(f"    ⚠️ Bỏ qua (Danh sách loại trừ): {ten_cong_ty[:30]}...")
                            continue
                            
                        if ten_cong_ty.lower() in existing_names:
                            print(f"    ⏭️ Bỏ qua (Đã có): {ten_cong_ty[:30]}...")
                            continue

                        print(f"    ⏳ Đang trích xuất: {ten_cong_ty[:40]}...")

                        # 2. Mã số thuế
                        ma_so_thue = ""
                        mst_match = re.search(r'Mã\s*số\s*thuế\s*[:\-]\s*([^\n]+)', body_text, re.IGNORECASE)
                        if mst_match:
                            ma_so_thue = mst_match.group(1).strip()
                            ma_so_thue = re.sub(r'[^\d\-]', '', ma_so_thue) 

                        # 3. Địa chỉ
                        dia_chi = ""
                        addr_match = re.search(r'Địa\s*chỉ\s*[:\-]\s*([^\n]+)', body_text, re.IGNORECASE)
                        if addr_match: 
                            dia_chi = addr_match.group(1).strip().rstrip('.')

                        # 4. Người đại diện
                        nguoi_dai_dien = ""
                        ndd_match = re.search(r'Người\s*đại\s*diện\s*[:\-]\s*([^\n]+)', body_text, re.IGNORECASE)
                        if ndd_match:
                            nguoi_dai_dien = ndd_match.group(1).strip().rstrip('.')

                        # 5. SỐ ĐIỆN THOẠI & FAX (Quét theo hình thái)
                        raw_phones = re.findall(r'(?:0)[\d\s\.\-]{8,15}', body_text)
                        clean_phones = []
                        seen_digits = set()
                        
                        for rp in raw_phones:
                            digits = re.sub(r'\D', '', rp) 
                            if 9 <= len(digits) <= 11 and digits.startswith('0'):
                                if digits not in seen_digits:
                                    seen_digits.add(digits)
                                    clean_phones.append(rp.strip(' \n.-'))
                                    
                        so_dien_thoai_gop = " - ".join(clean_phones)[:250]

                        # 6. EMAIL
                        emails = email_regex.findall(body_text)
                        final_emails = list(set([e.lower() for e in emails if 'vwsa' not in e.lower()]))
                        email_safe = " - ".join(final_emails)[:250]

                        # 7. WEBSITE (Quét theo hình thái tên miền)
                        websites = []
                        for word in body_text.replace('\n', ' ').split():
                            word_clean = word.strip('.,:;()[]<>').lower()
                            if '@' in word_clean or 'vwsa.org.vn' in word_clean: 
                                continue
                            if word_clean.startswith('www.') or word_clean.startswith('http') or '.com' in word_clean or '.vn' in word_clean or '.net' in word_clean:
                                if len(word_clean) > 4 and '.' in word_clean: 
                                    if word_clean not in websites:
                                        websites.append(word_clean)
                                        
                        website = " - ".join(websites)[:250]

                        # 8. Ngành nghề kinh doanh
                        nganh_nghe = "Cấp thoát nước / Môi trường"
                        nn_match = re.search(r'(?:Ngành\s*nghề|Lĩnh\s*vực)(?:.*?)[:\-]\s*([^\n]+)', body_text, re.IGNORECASE)
                        if nn_match:
                            nganh_nghe = nn_match.group(1).strip().rstrip('.')
                        
                        # 9. CHẤM ĐIỂM DA_QUET_DEEP
                        if so_dien_thoai_gop.strip() and email_safe.strip() and website.strip():
                            da_quet_deep_val = 1
                        else:
                            da_quet_deep_val = 0

                        # ---------------- GHI VÀO DATABASE ----------------
                        data_row = {
                            "ten_cong_ty": ten_cong_ty,
                            "ma_so_thue": ma_so_thue, 
                            "dia_chi": dia_chi,
                            "nguoi_dai_dien": nguoi_dai_dien,
                            "facebook": "",           
                            "link_chi_tiet": comp_url,
                            "nganh_nghe": nganh_nghe[:250], 
                            "industry": "Hội Cấp thoát nước (VWSA)",        
                            "so_dien_thoai": so_dien_thoai_gop, 
                            "emails": email_safe,
                            "website": website,
                            "trang_thai": 1,
                            "da_quet_deep": da_quet_deep_val
                        }
                        
                        df = pd.DataFrame([data_row])
                        
                        for col in df.columns:
                            if col not in ['trang_thai', 'da_quet_deep']:
                                df[col] = df[col].astype(str).replace('nan', '')
                                
                        dtypes = {col: NVARCHAR for col in df.columns}
                        dtypes['trang_thai'] = Integer
                        dtypes['da_quet_deep'] = Integer
                        
                        df.to_sql(name=DB_CONFIG['table'], con=engine, if_exists='append', index=False, dtype=dtypes)
                        existing_names.add(ten_cong_ty.lower()) 
                        print(f"    ✅ Lưu thành công | Deep_Scan: {da_quet_deep_val}")

                    except Exception as de:
                        print(f"    ❌ Lỗi trích xuất trang chi tiết: {de}")
                    finally:
                        # Đóng tab sau khi xử lý xong để giải phóng bộ nhớ
                        detail_page.close()

                # ===================== TÌM VÀ CLICK NÚT NEXT =====================
                next_btn = page.locator('a:has-text("Next")').first
                if next_btn.count() > 0 and next_btn.is_visible():
                    next_url = next_btn.get_attribute('href')
                    if next_url:
                        current_url = next_url if next_url.startswith('http') else urllib.parse.urljoin('https://vwsa.org.vn', next_url)
                        page_number += 1
                    else:
                        print(f"    🏁 Hết trang. Đã quét xong toàn bộ danh sách hội viên!")
                        break
                else:
                    print(f"    🏁 Hết trang. Đã quét xong toàn bộ danh sách hội viên!")
                    break 

        except Exception as e:
            print(f"❌ Đã xảy ra lỗi tổng: {e}")
        finally:
            browser.close()
            print("\n" + "="*50)
            print(f"🏁 Dữ liệu VWSA đã được lưu vào SQL Server - Bảng {DB_CONFIG['table']}!")
            print("="*50)

if __name__ == "__main__":
    scrape_vwsa_data()