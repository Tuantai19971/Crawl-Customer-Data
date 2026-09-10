import pandas as pd
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine, text
import urllib.parse
import time
import re
import os
import json

# Cố gắng import stealth để che giấu danh tính bot
try:
    from playwright_stealth import stealth_sync
except ImportError:
    def stealth_sync(page):
        pass

# ==================== ĐỌC CẤU HÌNH TỪ UI ====================
try:
    with open('config.json', 'r', encoding='utf-8') as f:
        config = json.load(f)
    DB_CONFIG = config['DB_CONFIG']
except FileNotFoundError:
    print("❌ Lỗi: Không tìm thấy file config.json!")
    exit()
# ========================================================================

def get_db_engine():
    conn_str = (
        f"DRIVER={{{DB_CONFIG['driver']}}};"
        f"SERVER={DB_CONFIG['server']};"
        f"DATABASE={DB_CONFIG['database']};"
        "Trusted_Connection=yes;"
        "TrustServerCertificate=yes;"
    )
    quoted_conn_str = urllib.parse.quote_plus(conn_str)
    return create_engine(f"mssql+pyodbc:///?odbc_connect={quoted_conn_str}")

def extract_core_name(name):
    name = name.lower()
    name = re.sub(r'[àáạảãâầấậẩẫăằắặẳẵ]', 'a', name)
    name = re.sub(r'[èéẹẻẽêềếệểễ]', 'e', name)
    name = re.sub(r'[ìíịỉĩ]', 'i', name)
    name = re.sub(r'[òóọỏõôồốộổỗơờớợởỡ]', 'o', name)
    name = re.sub(r'[ùúụủũưừứựửữ]', 'u', name)
    name = re.sub(r'[ỳýỵỷỹ]', 'y', name)
    name = re.sub(r'đ', 'd', name)
    
    words_to_remove = ['cong ty', 'tnhh', 'co phan', 'cp', 'mtv', 'thuong mai', 'dich vu', 'tm', 'dv', 'tmdv', 'tap doan', 'dau tu', 'phat trien', 'xuat nhap khau', 'xnk']
    for w in words_to_remove:
        name = re.sub(r'\b' + w + r'\b', '', name)
        
    return re.sub(r'[^a-z0-9]', '', name)

def is_valid_vn_phone(phone_str):
    p = re.sub(r'\D', '', str(phone_str))
    if p.startswith('84'):
        p = '0' + p[2:]
        
    if len(p) == 10 and p.startswith('0'):
        valid_mobile_prefixes = [
            '032','033','034','035','036','037','038','039',
            '052','055','056','058','059',                  
            '070','076','077','078','079',                  
            '081','082','083','084','085','086','087','088','089',
            '090','091','092','093','094','095','096','097','098','099'
        ]
        return any(p.startswith(prefix) for prefix in valid_mobile_prefixes)
    elif len(p) == 11 and p.startswith('02'):
        return True
    elif p.startswith('1900') or p.startswith('1800'):
        return len(p) in [8, 10]
    return False

def deduplicate_phones(phone_list):
    seen = set()
    result = []
    for p in phone_list:
        clean_p = re.sub(r'\D', '', p)
        if clean_p not in seen and len(clean_p) >= 9:
            seen.add(clean_p)
            result.append(p)
    return result

def clean_and_dedup_emails(email_list):
    email_regex = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
    cleaned = []
    for e in email_list:
        match = email_regex.search(str(e))
        if match:
            email_str = match.group(0).lower()
            if email_str not in cleaned:
                cleaned.append(email_str)
    return cleaned

def filter_company_emails(raw_emails, official_website):
    if not raw_emails:
        return []
        
    cleaned_emails = []
    web_domain = ""
    if official_website:
        try:
            parsed = urllib.parse.urlparse(official_website)
            web_domain = parsed.netloc.lower().replace('www.', '')
        except: pass

    for email in raw_emails:
        email_lower = email.lower()
        email_domain = email_lower.split('@')[-1]
        
        if web_domain and web_domain in email_domain:
            if email not in cleaned_emails:
                cleaned_emails.insert(0, email)
        else:
            if not any(bad in email_domain for bad in ['hosocongty', 'trangvang', 'masothue', 'dauthau', 'misa', 'vnbuyerguide']):
                if email not in cleaned_emails:
                    cleaned_emails.append(email)
                    
    return cleaned_emails

def extract_smart_contacts(page, email_blacklist_regex=None):
    emails, raw_phones = set(), set()
    try:
        mail_links = page.locator('a[href^="mailto:"]').all()
        for a in mail_links:
            href = a.get_attribute('href')
            if href:
                clean_email = href.lower().replace('mailto:', '').split('?')[0].strip()
                if "@" in clean_email:
                    if email_blacklist_regex and email_blacklist_regex.search(clean_email):
                        continue
                    emails.add(clean_email)
        phone_links = page.locator('a[href^="tel:"], a[href*="zalo.me/"]').all()
        for a in phone_links:
            href = a.get_attribute('href')
            if href:
                if 'tel:' in href.lower():
                    raw_phones.add(href.lower().replace('tel:', '').replace(' ', '').replace('.', ''))
                elif 'zalo.me/' in href.lower():
                    raw_phones.add(href.lower().split('zalo.me/')[-1].split('?')[0].strip())
    except Exception: pass 
    valid_phones = [p for p in raw_phones if is_valid_vn_phone(p)]
    return list(emails), valid_phones

# ==================== VŨ KHÍ MỚI: MÁY QUÉT ĐỊA CHỈ THÔNG MINH ====================
def extract_address_from_text(text):
    if not text: return ""
    # 1. Tìm theo nhãn
    addr_match = re.search(r'(?:Địa chỉ|Trụ sở chính|Trụ sở|Address|Add)\s*[:\-]\s*([^\n]+)', text, re.IGNORECASE)
    if addr_match:
        raw_addr = addr_match.group(1).strip()
        # Chặt bỏ phần rác nếu địa chỉ dính chung dòng với Điện thoại/Email
        clean_addr = re.split(r'(?i)\s*(?:Điện thoại|Email|Website|Fax|Mã số|SĐT|Tel|Hotline|Phone)', raw_addr)[0].strip()
        if clean_addr: return clean_addr
        
    # 2. Tìm mờ theo cấu trúc địa danh Việt Nam (chứa Phường/Xã + Quận/Huyện/Tỉnh/Thành phố)
    for line in text.split('\n'):
        line_lower = line.lower()
        if ('phường' in line_lower or 'xã ' in line_lower) and ('quận' in line_lower or 'huyện' in line_lower or 'thành phố' in line_lower or 'tp ' in line_lower or 'tỉnh' in line_lower):
            if len(line) < 200: # Tránh quét nhầm nguyên đoạn văn bản dài
                return line.strip()
    return ""

def standalone_deep_search_update():
    print("🚀 Khởi chạy [Đào sâu Tối ưu AI/Google/Maps/Web]...")
    engine = get_db_engine()

    print("🛠️ Đang kiểm tra cấu trúc bảng, tự động thêm các cột còn thiếu...")
    alter_table_sql = text(f"""
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'website') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [website] NVARCHAR(MAX);
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'emails') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [emails] NVARCHAR(MAX);
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'so_dien_thoai') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [so_dien_thoai] NVARCHAR(MAX);
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'dia_chi') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [dia_chi] NVARCHAR(MAX);
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'facebook') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [facebook] NVARCHAR(MAX);

        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'trang_thai') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [trang_thai] INT DEFAULT 1;
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'da_quet_deep') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [da_quet_deep] INT DEFAULT 0;
    """)
    try:
        with engine.begin() as conn:
            conn.execute(alter_table_sql)
    except Exception as e:
        print(f"❌ Thêm cột thất bại: {e}")
        return

    try:
        # Lấy khách hàng bị khuyết ít nhất 1 trong 4 trường thông tin
        query = f"""
            SELECT * FROM {DB_CONFIG['table']} 
            WHERE (so_dien_thoai IS NULL OR LTRIM(RTRIM(so_dien_thoai)) = '')
               OR (emails IS NULL OR LTRIM(RTRIM(emails)) = '')
               OR (website IS NULL OR LTRIM(RTRIM(website)) = '')
               OR (dia_chi IS NULL OR LTRIM(RTRIM(dia_chi)) = '')
        """
        df_source = pd.read_sql(query, engine)
    except Exception as e:
        print(f"❌ Đọc cơ sở dữ liệu thất bại: {e}")
        return

    processed_companies = set()
    if 'da_quet_deep' in df_source.columns:
        done_df = df_source[df_source['da_quet_deep'] == 1]
        processed_companies.update(done_df['ten_cong_ty'].dropna().tolist())

    print(f"🔄 Có {len(df_source)} công ty đang thiếu thông tin. Bỏ qua {len(processed_companies)} công ty đã được Deep Scan trước đó...")

    email_regex = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
    phone_regex = re.compile(r'(?:\+84|0|1900|1800)(?:[-.\s]?\d){7,10}\b')

    EXCLUDE_DOMAINS = [
      'hosocongty.vn', 'trangvangvietnam.com', 'masothue.com', 'thongtindoanhnghiep.co', 
        'tratencongty.com', 'topcv.vn', 'vietnamworks.com', 'vieclam24h.vn', 'careerbuilder.vn', 
        'timviec365.vn', 'infodoanhnghiep.com', 'doanhnghiepmoi.vn', 'youtube.com', 'tiktok.com', 
        'linkedin.com', 'thuvienphapluat.vn', 'softspace.vn', 'tracuunnt.gdt.gov.vn', 'danhba.vn', 
        'xinvoice.vn', 'yellowpages.vn', 'dauthau.net', 'dauthau.asia', 'asp.misa.vn', 'glints.com', 
        'dulieuphapluat.vn', 'niengiamtrangvang.com', 'trangvangtructuyen.vn', 'shopee.vn', 'tiki.vn', 
        'lazada.vn', 'dongnaitw.com', 'masothue.vn', 'doanhnghiep.org', 'thuonghieu.net', 'tracuu.vn',
        'vnbuyerguide.com', 'b2bvietnam.com', 'trangvangdoanhnghiep.vn', 'hosodn.vn', 'masocongty.vn',
        'doanhnghiepvn.vn', 'tinhte.vn'
    ]
    blacklist_domains_pattern = '|'.join([d.replace('.', r'\.') for d in EXCLUDE_DOMAINS])
    BLACKLIST_EMAILS = re.compile(r'@(' + blacklist_domains_pattern + r'|gov\.vn|chinhphu\.vn)', re.IGNORECASE)

    JUNK_PHONES = [
        "02471079799", "02871079799", "02473092828", "1900633682", "1900636851", "19005454",
        "02488884288", "02888884288", "19006750", "18006750", 
        "0123456789", "0987654321", "0909090909", "0904634288", "0909506533"
    ]
    BLACKLIST_PHONES = re.compile(r'(' + '|'.join(JUNK_PHONES) + r')')

    with sync_playwright() as p:
        user_data_dir = os.path.join(os.getcwd(), "chrome_profile_deep_search")
        context = p.chromium.launch_persistent_context(
            user_data_dir=user_data_dir, headless=False,
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.pages[0] if context.pages else context.new_page()
        stealth_sync(page) 

        for index, row in df_source.iterrows():
            company_name = row['ten_cong_ty']
            if company_name in processed_companies: continue
                
            print(f"\n🔍 [Tiến độ {index+1}/{len(df_source)}] Đang tìm kiếm: 【{company_name}】")
            company_status = 1

            existing_web = str(row['website']).strip() if 'website' in df_source.columns and pd.notna(row['website']) and str(row['website']).strip() != 'None' else ""
            existing_email = str(row['emails']).strip() if 'emails' in df_source.columns and pd.notna(row['emails']) and str(row['emails']).strip() != 'None' else ""
            existing_phone = str(row['so_dien_thoai']).strip() if 'so_dien_thoai' in df_source.columns and pd.notna(row['so_dien_thoai']) and str(row['so_dien_thoai']).strip() != 'None' else ""
            existing_address = str(row['dia_chi']).strip() if 'dia_chi' in df_source.columns and pd.notna(row['dia_chi']) and str(row['dia_chi']).strip() != 'None' else ""
            existing_fb = str(row['facebook']).strip() if 'facebook' in df_source.columns and pd.notna(row['facebook']) and str(row['facebook']).strip() != 'None' else ""
            
            needs_web = not bool(existing_web)
            needs_email = not bool(existing_email)
            needs_phone = not bool(existing_phone)
            needs_address = not bool(existing_address)

            print(f"  📌 Trạng thái hiện tại: Web [{needs_web}] | Email [{needs_email}] | SĐT [{needs_phone}] | Đ.Chỉ [{needs_address}]")

            # =========================================================================
            # KHỞI TẠO TẤT CẢ BIẾN ĐỂ TRÁNH LỖI UNBOUNDLOCALERROR KHI BỎ QUA CÁC BƯỚC
            # =========================================================================
            final_web, fallback_web = "", ""
            final_fb = existing_fb
            
            ai_emails, ai_phones, ai_web, ai_address = [], [], "", ""
            web_emails, valid_web_phones = [], []
            serp_emails, valid_serp_phones = [], []
            
            web_address, maps_address, dir_address = "", "", ""
            valid_maps_phones = []
            
            try:
                search_query = urllib.parse.quote(f"{company_name} thông tin liên hệ")
                page.goto(f"https://www.google.com/search?q={search_query}")
                
                if "sorry/index" in page.url or page.locator('form#captcha-form').count() > 0 or page.locator('.g-recaptcha').count() > 0:
                    page.wait_for_selector('div#search', timeout=120000)
                else:
                    page.wait_for_selector('div#search', timeout=5000)

                print("  ⏳ Đang chờ Google AI / Bảng tri thức tải dữ liệu (5s)...")
                time.sleep(5)

                google_ai_text = page.locator('body').inner_text()
                
                ai_web = ""
                final_fb = ""
                
                # ================= BƯỚC 1: LẤY THÔNG TIN TỪ GOOGLE AI =================
                print("  👀 [Hành vi người dùng] Đang đọc lướt để tìm liên kết Website...")
                lines = google_ai_text.split('\n')
                target_link_text = ""
                
                for line in lines:
                    line_lower = line.lower()
                    if any(kw in line_lower for kw in ['website:', 'trang web:', 'trang chủ:', 'website chính thức:', 'website quốc tế:']):
                        parts = line.split(':')
                        if len(parts) > 1:
                            target_link_text = parts[-1].strip()
                            if target_link_text: 
                                break 
                            
                if target_link_text:
                    url_match = re.search(r'(https?://[^\s]+|www\.[^\s]+|[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})', target_link_text)
                    if url_match:
                        ai_web = url_match.group(0).strip()
                        if not ai_web.startswith('http'): ai_web = 'http://' + ai_web
                        print(f"  🔗 Mắt bot đọc được URL hiển thị rõ: {ai_web}")
                    else:
                        print(f"  🖱️ Thấy Text Link '{target_link_text}'. Đang xử lý bóc tách link gốc...")
                        try:
                            potential_links = page.get_by_role("link").filter(has_text=target_link_text).all()
                            
                            target_href = ""
                            for lnk in potential_links:
                                href = lnk.get_attribute('href')
                                if href and 'google.com/search' not in href and 'policies.google.com' not in href:
                                    target_href = href
                                    break
                            
                            if target_href:
                                full_target_url = target_href if target_href.startswith('http') else urllib.parse.urljoin('https://www.google.com', target_href)

                                if 'facebook.com' in full_target_url:
                                    final_fb = full_target_url
                                    print(f"  👍 Nhận diện đây là Fanpage: {final_fb}")
                                else:
                                    # CHỐNG LỖI MÃ HÓA GOOGLE REDIRECT (/goto?url=...)
                                    new_page = None
                                    try:
                                        new_page = context.new_page()
                                        new_page.goto(full_target_url, timeout=15000)
                                        new_page.wait_for_load_state('domcontentloaded', timeout=10000)
                                        time.sleep(2) 
                                        
                                        final_url = new_page.url
                                        if 'google.com' not in final_url and 'about:blank' not in final_url:
                                            ai_web = final_url
                                            print(f"  🔗 Chuyển hướng thành công! URL đích thực là: {ai_web}")
                                        else:
                                            raise Exception("Trang đích bị lỗi hoặc chặn")
                                    except Exception as e:
                                        if 'google.com/url' in full_target_url:
                                            try:
                                                parsed = urllib.parse.urlparse(full_target_url)
                                                qs = urllib.parse.parse_qs(parsed.query)
                                                if 'q' in qs: ai_web = qs['q'][0]
                                                elif 'url' in qs: ai_web = qs['url'][0]
                                            except: pass
                                        
                                        if not ai_web:
                                            print(f"  ⚠️ Link bị mã hóa sâu, bỏ qua để xuống tìm thủ công ở kết quả tìm kiếm.")
                                    finally:
                                        if new_page:
                                            try: new_page.close()
                                            except: pass
                        except Exception as e:
                            print(f"  ⚠️ Lỗi khi xử lý Text Link: {e}")

                if not ai_web and needs_web:
                    print("  👀 Trượt Tổng quan AI. Chuyển sang đọc Tiêu đề kết quả tự nhiên...")
                    core_name = extract_core_name(company_name)
                    
                    def scan_organic_page():
                        results = page.locator('div.g').all()
                        for res in results:
                            try:
                                title = res.locator('h3').first.inner_text().lower()
                                href = res.locator('a').first.get_attribute('href')
                                
                                if not href or not href.startswith('http') or 'google.com' in href: continue
                                if any(ex in href for ex in EXCLUDE_DOMAINS): continue
                                
                                domain_raw = urllib.parse.urlparse(href).netloc.lower().replace('www.', '').split('.')[0].replace('-', '')
                                
                                if (len(core_name) >= 3 and core_name in domain_raw) or (core_name in title):
                                    if 'facebook.com' in href:
                                        nonlocal final_fb
                                        if not final_fb: final_fb = href
                                        continue
                                    
                                    homepage_url = f"{urllib.parse.urlparse(href).scheme}://{urllib.parse.urlparse(href).netloc}"
                                    return homepage_url
                            except: pass
                        return None
                        
                    ai_web = scan_organic_page()
                    if ai_web:
                        print(f"  🎯 Đã tìm thấy Website khớp Tên công ty ở Trang 1: {ai_web}")
                    else:
                        print("  ⏭️ Không thấy trên Trang 1. Bot đang bấm sang Trang 2...")
                        try:
                            next_btn = page.locator('a#pnnext, a:has-text("Tiếp")').first
                            if next_btn.count() > 0:
                                next_btn.click(force=True)
                                page.wait_for_load_state('domcontentloaded', timeout=10000)
                                time.sleep(2.5) 
                                
                                ai_web = scan_organic_page()
                                if ai_web:
                                    print(f"  🎯 Đã tìm thấy Website khớp Tên công ty ở Trang 2: {ai_web}")
                                else:
                                    print("  🤷‍♀️ Lục tung cả Trang 2 cũng không có thông tin khớp.")
                        except Exception as e:
                            print("  ⚠️ Lỗi khi chuyển sang Trang 2.")
                            
                if google_ai_text:
                    ai_text_lower = google_ai_text.lower()
                    
                    INACTIVE_KEYWORDS = [
                        'ngừng hoạt động', 'ngưng hoạt động', 
                        'chấm dứt hiệu lực mã số thuế', 'chấm dứt mã số thuế',
                        'đã giải thể', 'hoàn thành thủ tục chấm dứt',
                        'đóng cửa vĩnh viễn', 'permanently closed',
                        'tạm ngừng kinh doanh', 'không còn hoạt động'
                    ]

                    NOT_FOUND_KEYWORDS = [
                        'không có doanh nghiệp chính thức nào',
                        'không tìm thấy doanh nghiệp chính thức nào',
                        'không có công ty chính thức nào',
                        'không có thông tin về doanh nghiệp',
                        'không tìm thấy thông tin doanh nghiệp',
                        'không có số điện thoại liên hệ hay thông tin giao dịch' ,
                        'không có thông tin chính thức'
                    ]
                    
                    is_inactive = any(kw in ai_text_lower for kw in INACTIVE_KEYWORDS)
                    is_not_found = any(kw in ai_text_lower for kw in NOT_FOUND_KEYWORDS)

                    if is_inactive or is_not_found:
                        company_status = 0
                        if is_inactive:
                            print("  🛑 Google AI xác nhận: Doanh nghiệp ĐÃ NGỪNG HOẠT ĐỘNG / GIẢI THỂ!")
                        else:
                            print("  ⚠️ Google AI thông báo: KHÔNG TÌM THẤY thông tin doanh nghiệp chính thức!")
                        
                        update_sql = text(f"""
                            UPDATE {DB_CONFIG['table']}
                            SET da_quet_deep = 1, trang_thai = 0
                            WHERE ten_cong_ty = :name
                        """)
                        try:
                            with engine.begin() as conn:
                                conn.execute(update_sql, {"name": company_name})
                            print("  💾 Đã cập nhật trạng thái [NGƯNG HOẠT ĐỘNG (0)] vào DB (Bỏ qua quét sâu).")
                            processed_companies.add(company_name)
                        except Exception as db_e:
                            print(f"  ❌ Ghi DB thất bại: {db_e}")
                        
                        time.sleep(2)
                        continue 

                    ai_emails = [e for e in set(email_regex.findall(google_ai_text)) if not BLACKLIST_EMAILS.search(e)]
                    ai_raw_phones = [p for p in set(phone_regex.findall(google_ai_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                    ai_phones = deduplicate_phones([p for p in ai_raw_phones if is_valid_vn_phone(p)])
                    
                    # Bóc tách địa chỉ từ AI Overview
                    if needs_address:
                        ai_address = extract_address_from_text(google_ai_text)
                    
                    if ai_phones or ai_emails or ai_web or ai_address:
                        print(f"  🤖 Dữ liệu Google AI: SĐT {ai_phones} | Email {ai_emails} | Web {ai_web} | Đ/c: {ai_address[:30]}")

                still_need_web = needs_web and not bool(ai_web)
                still_need_email = needs_email and len(ai_emails) == 0
                still_need_phone = needs_phone and len(ai_phones) == 0
                still_need_address = needs_address and not bool(ai_address)

                # ================= BƯỚC 2: QUÉT THẲNG TRANG WEB ĐÍCH =================
                if not (still_need_web or still_need_email or still_need_phone or still_need_address):
                    print("  🌟 NGUỒN GOOGLE AI ĐÃ ĐỦ THÔNG TIN! Bỏ qua quét sâu...")
                    final_web = ai_web
                    web_emails = ai_emails
                    valid_web_phones = ai_phones
                else:
                    google_text = page.locator('body').inner_text()
                    if 'không có doanh nghiệp chính thức nào' in google_text.lower():
                        company_status = 0
                    serp_emails = [e for e in set(email_regex.findall(google_text)) if not BLACKLIST_EMAILS.search(e)]
                    raw_serp_phones = [p for p in set(phone_regex.findall(google_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                    valid_serp_phones = deduplicate_phones([p for p in raw_serp_phones if is_valid_vn_phone(p)])

                    search_links = page.locator('div#search a:not(.fl)').all()
                    valid_websites = []
                    
                    if not needs_web and existing_web: valid_websites.append(existing_web)
                    elif ai_web: valid_websites.append(ai_web)

                    core_name = extract_core_name(company_name)
                    organic_rank = 0

                    for link_elem in search_links:
                        try:
                            href = link_elem.get_attribute('href')
                            if not href or not href.startswith('http') or 'google.com' in href: 
                                continue
                            
                            parsed_url = urllib.parse.urlparse(href)
                            domain = parsed_url.netloc.lower().replace('www.', '')
                            homepage_url = f"{parsed_url.scheme}://{parsed_url.netloc}"
                            
                            if 'facebook.com' in domain and not final_fb:
                                if '/share.php' not in href and 'sharer' not in href and '/groups/' not in href: 
                                    link_title = link_elem.inner_text() or ""
                                    if len(core_name) >= 2 and (core_name in href.lower().replace('-', '').replace('_', '').replace('.', '') or core_name in extract_core_name(link_title)):
                                        final_fb = href
                                        print(f"  👍 Google tìm thấy Fanpage: {final_fb}")
                                continue
                                
                            if not fallback_web and 'facebook.com' not in domain:
                                fallback_web = href

                            if any(ex_domain in domain for ex_domain in EXCLUDE_DOMAINS):
                                continue

                            organic_rank += 1
                            domain_raw = domain.split('.')[0].replace('-', '')
                            is_name_match = len(core_name) >= 3 and (domain_raw in core_name or core_name in domain_raw)
                            is_top_result = organic_rank <= 3
                            
                            if (is_name_match or is_top_result) and homepage_url not in valid_websites:
                                valid_websites.append(homepage_url)
                                print(f"  ⭐ Website tiềm năng (Top {organic_rank}, Khớp tên: {is_name_match}): {homepage_url}")
                        except: pass
                    first_successful_web = ""
                    
                    for candidate_web in valid_websites:
                        final_web = candidate_web
                        explicit_emails, explicit_phones = [], []
                        
                        def scan_explicit_lines(text_content):
                            for line in text_content.split('\n'):
                                line_lower = line.lower()
                                if any(kw in line_lower for kw in ['email','Email', 'e-mail', 'hòm thư', 'mail', 'EMAIL']):
                                    match = email_regex.search(line)
                                    if match and not BLACKLIST_EMAILS.search(match.group(0)): explicit_emails.append(match.group(0))
                                if any(kw in line_lower for kw in ['hotline', 'tổng đài', 'cskh', 'số điện thoại', 'điện thoại', 'Fax', 'Số Fax'
                                                                   'Điện thoại' 'sđt', 'phone', 'Phone', 'tel', 'Tel', 'Telephone']):
                                    matches = phone_regex.findall(line)
                                    for m in matches:
                                        if not BLACKLIST_PHONES.search(re.sub(r'\D', '', m)) and is_valid_vn_phone(m): explicit_phones.append(m)
                                        
                        print(f"  🌐 Truy cập trang web: {final_web}")
                        page_loaded_successfully = False
                        try:
                            for attempt in range(2):
                                try:
                                    page.goto(final_web, timeout=10000) 
                                    smart_emails, smart_phones = extract_smart_contacts(page, BLACKLIST_EMAILS) 
                                    page.wait_for_load_state('domcontentloaded', timeout=10000)
                                    time.sleep(1.5)
                                    page_loaded_successfully = True
                                    break
                                except Exception:
                                    if attempt < 1: time.sleep(2)
                                    else: break
                            
                            if not page_loaded_successfully:
                                final_web = ""
                                continue
                                
                            if not first_successful_web: first_successful_web = final_web
                            
                            try:
                                footer_loc = page.locator('footer')
                                if footer_loc.count() > 0: scan_explicit_lines(footer_loc.first.inner_text())
                            except: pass

                            web_text = page.locator('body').inner_text()
                            scan_explicit_lines(web_text)
                            
                            # Quét Địa chỉ từ web
                            if still_need_address and not web_address:
                                web_address = extract_address_from_text(web_text)
                            
                            regex_emails = [e for e in email_regex.findall(web_text) if not BLACKLIST_EMAILS.search(e)]
                            regex_phones = [p for p in set(phone_regex.findall(web_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p)) and is_valid_vn_phone(p)]
                            
                            web_emails.extend(explicit_emails + smart_emails + regex_emails)
                            valid_web_phones.extend(explicit_phones + smart_phones + regex_phones)
                            
                            contact_link = None
                            for wl in page.locator('a').all():
                                try:
                                    whref = wl.get_attribute('href')
                                    if not whref: continue
                                    if 'facebook.com/' in whref and not final_fb: final_fb = whref
                                    if ('lien-he' in whref.lower() or 'contact' in whref.lower()) and not contact_link:
                                        if whref.startswith('http'): contact_link = whref
                                        elif whref.startswith('/'): contact_link = final_web.rstrip('/') + whref
                                except: pass
                                    
                            if contact_link:
                                try:
                                    page.goto(contact_link, timeout=10000)
                                    page.wait_for_load_state('domcontentloaded', timeout=10000)
                                    time.sleep(1.5)
                                    
                                    c_smart_emails, c_smart_phones = extract_smart_contacts(page, BLACKLIST_EMAILS)
                                    contact_text = page.locator('body').inner_text()
                                    scan_explicit_lines(contact_text)
                                    
                                    # Quét địa chỉ trong trang Liên hệ
                                    if still_need_address and not web_address:
                                        web_address = extract_address_from_text(contact_text)
                                    
                                    c_regex_emails = [e for e in email_regex.findall(contact_text) if not BLACKLIST_EMAILS.search(e)]
                                    c_regex_phones = [p for p in set(phone_regex.findall(contact_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p)) and is_valid_vn_phone(p)]
                                    
                                    web_emails.extend(explicit_emails + c_smart_emails + c_regex_emails)
                                    valid_web_phones.extend(explicit_phones + c_smart_phones + c_regex_phones)
                                except: pass

                            web_emails = clean_and_dedup_emails(web_emails)
                            valid_web_phones = deduplicate_phones(valid_web_phones)

                            if web_emails or valid_web_phones or web_address:
                                print("  ✅ Trích xuất dữ liệu Website thành công!")
                                break 
                            else:
                                final_web = "" 
                        except Exception:
                            final_web = ""
                            
                    if not final_web and first_successful_web:
                        final_web = first_successful_web

                    web_emails = clean_and_dedup_emails(ai_emails + web_emails + serp_emails)
                    valid_web_phones = deduplicate_phones(ai_phones + valid_web_phones + valid_serp_phones)
                    if ai_web and not final_web: final_web = ai_web
                    
                # ================= BƯỚC 3: QUÉT SÂU GOOGLE MAPS =================
                if (still_need_phone and not valid_web_phones) or (still_need_address and not web_address and not ai_address):
                    print(f"  🗺️ Mở Google Maps cào thêm thông tin...")
                    try:
                        maps_query = urllib.parse.quote(company_name)
                        maps_url = f"https://www.google.com/maps/search/{maps_query}"
                        page.goto(maps_url, timeout=15000)
                        
                        page.wait_for_selector('div[role="main"]', timeout=10000)
                        time.sleep(3) 
                        
                        raw_maps_phones = []
                        maps_text = page.locator('div[role="main"]').inner_text()

                        if any(kw in maps_text.lower() for kw in ['đóng cửa vĩnh viễn', 'permanently closed', 'Ngưng hoạt động']):
                            print("  ⚠️ Cảnh báo: Google Maps báo cáo địa điểm này đã ĐÓNG CỬA VĨNH VIỄN!")
                            company_status = 0
                            
                        # Lấy SĐT từ Maps
                        found_phones = phone_regex.findall(maps_text)
                        for p in found_phones:
                            if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p)):
                                raw_maps_phones.append(p)
                        
                        valid_maps_phones = [phone for phone in raw_maps_phones if is_valid_vn_phone(phone)]
                        
                        if valid_maps_phones:
                            valid_web_phones = deduplicate_phones(valid_maps_phones)
                            print(f"  📍 Google Maps tìm thấy SĐT: {valid_web_phones}")
                            if not fallback_web: fallback_web = maps_url
                            
                        # Lấy địa chỉ từ Maps
                        if still_need_address and not web_address and not ai_address:
                            maps_address = extract_address_from_text(maps_text)
                            if maps_address: print(f"  📍 Google Maps tìm thấy Địa chỉ: {maps_address[:40]}...")
                            
                    except Exception as e:
                        print(f"  ⚠️ Bỏ qua Maps hoặc có lỗi: {e}")

                # ================= BƯỚC 4: QUÉT DỰ PHÒNG DANH BẠ DOANH NGHIỆP =================
                if (still_need_phone and not valid_web_phones and not valid_maps_phones) or (still_need_address and not web_address and not ai_address and not maps_address):
                    print(f"  🏢 Maps vẫn trắng thông tin. Buộc chuyển sang quét từ danh bạ doanh nghiệp...")
                    try:
                        dir_query = urllib.parse.quote(f"{company_name} số điện thoại mã số thuế")
                        page.goto(f"https://www.google.com/search?q={dir_query}", timeout=10000)
                        time.sleep(2)
                        
                        DIRECTORY_SITES = ['masothue.com', 'masothue.vn', 'hosocongty.vn', 'trangvangvietnam.com', 'dongnaitw.com', 'doanhnghiep.org']
                        search_links = page.locator('div#search a').all()
                        
                        dir_link_found = None
                        for link in search_links:
                            href = link.get_attribute('href')
                            if href and any(d in href for d in DIRECTORY_SITES):
                                dir_link_found = href
                                break 
                                
                        if dir_link_found:
                            print(f"  👉 Đang chui vào danh bạ: {dir_link_found}")
                            page.goto(dir_link_found, timeout=10000)
                            page.wait_for_load_state('domcontentloaded', timeout=10000)
                            time.sleep(2) 
                            
                            dir_text = page.locator('body').inner_text()

                            if any(kw in dir_text.lower() for kw in ['ngừng hoạt động', 'đã giải thể', 'chấm dứt hoạt động', 'không hoạt động tại địa chỉ', 'Ngưng hoạt động', 'Đóng cửa vĩnh viễn']):
                                print("  ⚠️ Cảnh báo: Mã số thuế báo cáo công ty đã NGỪNG HOẠT ĐỘNG hoặc GIẢI THỂ!")
                                company_status = 0

                            # SĐT từ danh bạ
                            raw_dir_phones = [p for p in set(phone_regex.findall(dir_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                            valid_dir_phones = [phone for phone in raw_dir_phones if is_valid_vn_phone(phone)]
                            
                            if valid_dir_phones:
                                valid_web_phones = deduplicate_phones(valid_dir_phones)
                                print(f"  ✅ Vét thành công SĐT từ trang quản lý doanh nghiệp: {valid_web_phones}")
                                
                            # Địa chỉ từ danh bạ
                            if still_need_address and not web_address and not ai_address and not maps_address:
                                dir_address = extract_address_from_text(dir_text)
                                if dir_address: print(f"  ✅ Danh bạ tìm thấy Địa chỉ: {dir_address[:40]}...")
                                
                    except Exception as e:
                        print(f"  ⚠️ Lỗi quét danh bạ: {e}")

                if not final_web and (valid_web_phones or web_emails):
                    final_web = fallback_web
                    if final_web:
                        print(f"  🔄 Dùng link kết quả Google/Maps làm Website dự phòng: {final_web}")

            except Exception as loop_e:
                print(f"  ⚠️ Lỗi xử lý luồng: {loop_e}")
            
            # --- ÁP DỤNG HÀM LỌC EMAIL CHUẨN XÁC THEO TÊN MIỀN WEBSITE ---
            combined_emails = clean_and_dedup_emails(web_emails)
            filtered_web_emails = filter_company_emails(combined_emails, final_web)

            final_emails = []
            if filtered_web_emails:
                priority_emails, other_emails = [], []
                for email in filtered_web_emails:
                    email_prefix = email.split('@')[0].lower()
                    if any(junk in email_prefix for junk in ['ketoan', 'nhansu', 'tuyendung']): continue
                    if any(prio in email_prefix for prio in ['contact', 'info', 'sales', 'kinhdoanh', 'hotro', 'cskh']):
                        priority_emails.append(email)
                    else:
                        other_emails.append(email)
                final_emails = priority_emails + other_emails
            
            final_phones = []
            if valid_web_phones:
                landline_phones, other_phones = [], []
                for phone in valid_web_phones:
                    clean_phone = re.sub(r'\D', '', phone)
                    if clean_phone.startswith('02') or clean_phone.startswith('1900') or clean_phone.startswith('1800'):
                        landline_phones.append(phone)
                    else:
                        other_phones.append(phone)
                final_phones = landline_phones + other_phones

            # Hợp nhất địa chỉ tìm được
            final_address_extracted = ai_address or web_address or maps_address or dir_address

            str_web_new = final_web if final_web else ""
            str_fb_new = final_fb if final_fb else ""
            str_email_new = " - ".join(final_emails[:2]) if final_emails else ""
            str_phone_new = " - ".join(final_phones[:2]) if final_phones else ""
            str_address_new = final_address_extracted if final_address_extracted else ""

            update_web = str_web_new if needs_web else existing_web
            update_email = str_email_new if needs_email else existing_email
            update_phone = str_phone_new if needs_phone else existing_phone
            update_address = str_address_new if needs_address else existing_address
            update_fb = str_fb_new if not existing_fb else existing_fb
            
            if not update_web and not update_email and not update_phone and not update_fb and not update_address:
                print("  🤷‍♂️ Không tìm thấy thông tin liên hệ mới cho công ty này.")

            update_sql = text(f"""
                UPDATE {DB_CONFIG['table']}
                SET website = :web, emails = :email, so_dien_thoai = :phone, dia_chi = :address, facebook = :fb, da_quet_deep = 1, trang_thai = :status
                WHERE ten_cong_ty = :name
            """)
            
            try:
                with engine.begin() as conn:
                    conn.execute(update_sql, {
                        "web": update_web, 
                        "email": update_email, 
                        "phone": update_phone, 
                        "address": update_address,
                        "fb": update_fb,
                        "status": company_status,
                        "name": company_name
                    })
                if company_status == 0:
                    print(f"  🛑 Đã lưu DB (Cập nhật thành công) - Trạng thái: NGƯNG HOẠT ĐỘNG (0)")
                else:
                    print(f"  💾 Đã lưu DB (Cập nhật thành công) - Trạng thái: ĐANG HOẠT ĐỘNG (1)")
                processed_companies.add(company_name)
            except Exception as db_e:
                print(f"  ❌ Ghi thất bại: {db_e}")
            
            time.sleep(3) 

        context.close()

if __name__ == "__main__":
    standalone_deep_search_update()