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

# CẬP NHẬT: Hàm làm sạch và chống trùng lặp Email tuyệt đối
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
            
        IF COL_LENGTH('[dbo].[{DB_CONFIG['table']}]', 'facebook') IS NULL 
            ALTER TABLE [dbo].[{DB_CONFIG['table']}] ADD [facebook] NVARCHAR(MAX);
            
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
        query = f"SELECT * FROM {DB_CONFIG['table']} WHERE so_dien_thoai IS NULL OR LTRIM(RTRIM(so_dien_thoai)) = ''"
        df_source = pd.read_sql(query, engine)
    except Exception as e:
        print(f"❌ Đọc cơ sở dữ liệu thất bại: {e}")
        return

    processed_companies = set()
    if 'da_quet_deep' in df_source.columns:
        done_df = df_source[df_source['da_quet_deep'] == 1]
        processed_companies.update(done_df['ten_cong_ty'].dropna().tolist())

    print(f"🔄 Có {len(df_source)} công ty chưa có SĐT. Bỏ qua {len(processed_companies)} công ty đã quét trước đó...")

    email_regex = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
    phone_regex = re.compile(r'\b(?:0|1900|1800)(?:[-.\s]?\d){7,10}\b')

    # =========================================================================
    # CẬP NHẬT ĐỒNG BỘ & MỞ RỘNG DANH SÁCH ĐEN (Thêm vnbuyerguide và các trang B2B)
    # =========================================================================
    EXCLUDE_DOMAINS = [
        'hosocongty.vn', 'trangvangvietnam.com', 'masothue.com', 'thongtindoanhnghiep.co', 
        'tratencongty.com', 'topcv.vn', 'vietnamworks.com', 'vieclam24h.vn', 'careerbuilder.vn', 
        'timviec365.vn', 'infodoanhnghiep.com', 'doanhnghiepmoi.vn', 'youtube.com', 'tiktok.com', 
        'linkedin.com', 'thuvienphapluat.vn', 'softspace.vn', 'tracuunnt.gdt.gov.vn', 'danhba.vn', 
        'xinvoice.vn', 'yellowpages.vn', 'dauthau.net', 'dauthau.asia', 'asp.misa.vn', 'glints.com', 
        'dulieuphapluat.vn', 'niengiamtrangvang.com', 'trangvangtructuyen.vn', 'shopee.vn', 'tiki.vn', 
        'lazada.vn', 'dongnaitw.com', 'masothue.vn', 'doanhnghiep.org', 'thuonghieu.net', 'tracuu.vn',
        'vnbuyerguide.com', 'b2bvietnam.com', 'trangvangdoanhnghiep.vn', 'hosodn.vn', 'masocongty.vn' # Đã bổ sung
    ]
    
    blacklist_domains_pattern = '|'.join([d.replace('.', r'\.') for d in EXCLUDE_DOMAINS])
    BLACKLIST_EMAILS = re.compile(r'@(' + blacklist_domains_pattern + r'|gov\.vn|chinhphu\.vn)', re.IGNORECASE)
    # =========================================================================

    JUNK_PHONES = [
        "02471079799", "02871079799", "02473092828", "1900633682", "1900636851", "19005454",
        "02488884288", "02888884288", "19006750", "18006750", 
        "0123456789", "0987654321", "0909090909", "0904634288", "0909506533"
    ]
    BLACKLIST_PHONES = re.compile(r'(' + '|'.join(JUNK_PHONES) + r')')

    with sync_playwright() as p:
        user_data_dir = os.path.join(os.getcwd(), "chrome_profile_deep_search")
        context = p.chromium.launch_persistent_context(
            user_data_dir=user_data_dir, channel="msedge", headless=False,
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.pages[0] if context.pages else context.new_page()
        stealth_sync(page) 

        for index, row in df_source.iterrows():
            company_name = row['ten_cong_ty']
            if company_name in processed_companies: continue
                
            print(f"\n🔍 [Tiến độ {index+1}/{len(df_source)}] Đang tìm kiếm: 【{company_name}】")
            
            final_web, fallback_web = "", ""
            final_fb = row['facebook'] if 'facebook' in df_source.columns and pd.notna(row['facebook']) and str(row['facebook']).strip() != "" else ""
            
            ai_emails, ai_phones, ai_web = [], [], ""
            web_emails, valid_web_phones = [], []
            serp_emails, valid_serp_phones = [], []
            
            try:
                # ==============================================================
                # 🚀 VÒNG 1: QUÉT GOOGLE SEARCH (ƯU TIÊN AI & KNOWLEDGE PANEL)
                # ==============================================================
                search_query = urllib.parse.quote(f"{company_name} thông tin liên hệ")
                page.goto(f"https://www.google.com/search?q={search_query}")
                
                if "sorry/index" in page.url or page.locator('form#captcha-form').count() > 0 or page.locator('.g-recaptcha').count() > 0:
                    page.wait_for_selector('div#search', timeout=60000)
                else:
                    page.wait_for_selector('div#search', timeout=5000)

                print("  ⏳ Đang chờ Google AI / Bảng tri thức tải dữ liệu (5s)...")
                time.sleep(5)

                ai_kp_selectors = [
                    'div#rhs',                
                    'div.kp-wholepage',       
                    'div.M8OgIe',             
                    'div.gws-csf-random-features' 
                ]
                
                google_ai_text = ""
                for sel in ai_kp_selectors:
                    elements = page.locator(sel)
                    if elements.count() > 0:
                        for i in range(elements.count()):
                            try:
                                google_ai_text += elements.nth(i).inner_text() + "\n"
                                links = elements.nth(i).locator('a').all()
                                for a in links:
                                    href = a.get_attribute('href')
                                    txt = a.inner_text().lower()
                                    if href and href.startswith('http') and 'google.com' not in href:
                                        if 'website' in txt or 'trang web' in txt:
                                            ai_web = href
                            except: pass
                
                if google_ai_text:
                    ai_emails = [e for e in set(email_regex.findall(google_ai_text)) if not BLACKLIST_EMAILS.search(e)]
                    ai_raw_phones = [p for p in set(phone_regex.findall(google_ai_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                    ai_phones = deduplicate_phones([p for p in ai_raw_phones if is_valid_vn_phone(p)])
                    
                    if ai_phones or ai_emails or ai_web:
                        print(f"  🤖 Dữ liệu từ Google AI/Bảng tri thức: SĐT {ai_phones} | Email {ai_emails} | Web: {ai_web}")

                if ai_phones and ai_emails and ai_web:
                    print("  🌟 NGUỒN GOOGLE AI ĐÃ CUNG CẤP ĐẦY ĐỦ! Bỏ qua quét Website...")
                    final_web = ai_web
                    web_emails = ai_emails
                    valid_web_phones = ai_phones
                else:
                    # ==============================================================
                    # 🌐 VÒNG 2: ĐI SÂU VÀO CÁC WEBSITE CHÍNH THỨC
                    # ==============================================================
                    google_text = page.locator('body').inner_text()
                    serp_emails = [e for e in set(email_regex.findall(google_text)) if not BLACKLIST_EMAILS.search(e)]
                    raw_serp_phones = [p for p in set(phone_regex.findall(google_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                    valid_serp_phones = deduplicate_phones([p for p in raw_serp_phones if is_valid_vn_phone(p)])

                    search_links = page.locator('div#search a').all()
                    
                    valid_websites = []
                    if ai_web: valid_websites.append(ai_web)

                    for link_elem in search_links:
                        try:
                            href = link_elem.get_attribute('href')
                            if not href or not href.startswith('http'): continue
                            
                            if not fallback_web and 'google.com' not in href and 'facebook.com' not in href:
                                fallback_web = href
                            
                            if 'facebook.com/' in href and not final_fb:
                                if '/share.php' not in href and 'sharer' not in href and '/groups/' not in href: 
                                    core_comp_name = extract_core_name(company_name)
                                    link_title = link_elem.inner_text() if link_elem.inner_text() else ""
                                    if len(core_comp_name) >= 2 and (core_comp_name in href.lower().replace('-', '').replace('_', '').replace('.', '') or core_comp_name in extract_core_name(link_title)):
                                        final_fb = href
                                        print(f"  👍 Google tìm thấy Fanpage: {final_fb}")
                            
                            elif 'facebook.com' not in href and 'google.com' not in href:
                                if not any(domain in href for domain in EXCLUDE_DOMAINS):
                                    core_comp_name = extract_core_name(company_name)
                                    link_title = link_elem.inner_text() if link_elem.inner_text() else ""
                                    if len(core_comp_name) >= 2 and (core_comp_name in href.lower().replace('-', '').replace('_', '').replace('.', '') or core_comp_name in extract_core_name(link_title)):
                                        parsed_url = urllib.parse.urlparse(href)
                                        homepage_url = f"{parsed_url.scheme}://{parsed_url.netloc}"
                                        if homepage_url not in valid_websites:
                                            valid_websites.append(homepage_url)
                        except: pass

                    first_successful_web = ""
                    
                    for candidate_web in valid_websites:
                        final_web = candidate_web
                        explicit_emails, explicit_phones, explicit_webs = [], [], []
                        
                        def scan_explicit_lines(text_content):
                            for line in text_content.split('\n'):
                                line_lower = line.lower()
                                if any(kw in line_lower for kw in ['email','Email', 'e-mail', 'hòm thư', 'mail', 'EMAIL']):
                                    match = email_regex.search(line)
                                    if match and not BLACKLIST_EMAILS.search(match.group(0)): explicit_emails.append(match.group(0))
                                if any(kw in line_lower for kw in ['hotline', 'tổng đài', 'cskh', 'số điện thoại', 'Số điện thoại', 'điện thoại','Điện thoại', 'sđt', 'phone', 'tel', 'đt:', 'đt :', 'dt:', 'dt :']):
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
                                    
                                    c_regex_emails = [e for e in email_regex.findall(contact_text) if not BLACKLIST_EMAILS.search(e)]
                                    c_regex_phones = [p for p in set(phone_regex.findall(contact_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p)) and is_valid_vn_phone(p)]
                                    
                                    web_emails.extend(explicit_emails + c_smart_emails + c_regex_emails)
                                    valid_web_phones.extend(explicit_phones + c_smart_phones + c_regex_phones)
                                except: pass

                            web_emails = clean_and_dedup_emails(web_emails)
                            valid_web_phones = deduplicate_phones(valid_web_phones)

                            if web_emails or valid_web_phones:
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
                    
                # ==============================================================
                # 📍 VÒNG 3: QUÉT BỔ SUNG TỪ GOOGLE MAPS
                # ==============================================================
                if not valid_web_phones:
                    print(f"  🗺️ Vẫn chưa có SĐT. Mở Google Maps cào thêm...")
                    try:
                        maps_query = urllib.parse.quote(company_name)
                        maps_url = f"https://www.google.com/maps/search/{maps_query}"
                        page.goto(maps_url, timeout=15000)
                        page.wait_for_selector('div[role="main"]', timeout=5000)
                        time.sleep(2) 
                        
                        maps_text = page.locator('body').inner_text()
                        raw_maps_phones = [p for p in set(phone_regex.findall(maps_text)) if not BLACKLIST_PHONES.search(re.sub(r'\D', '', p))]
                        valid_maps_phones = [phone for phone in raw_maps_phones if is_valid_vn_phone(phone)]
                        
                        if valid_maps_phones:
                            valid_web_phones = deduplicate_phones(valid_maps_phones)
                            print(f"  📍 Google Maps tìm thấy SĐT: {valid_web_phones}")
                            if not fallback_web: fallback_web = maps_url
                    except Exception: pass

                if not final_web and (valid_web_phones or web_emails):
                    final_web = fallback_web
                    if final_web:
                        print(f"  🔄 Dùng link kết quả Google/Maps làm Website dự phòng: {final_web}")

            except Exception:
                print(f"  ⚠️ Lỗi xử lý luồng, đánh dấu chưa tìm thấy.")
            
            # --- BỘ LỌC ƯU TIÊN CUỐI CÙNG (Đã làm sạch mảng) ---
            final_emails = []
            if web_emails:
                priority_emails, other_emails = [], []
                for email in web_emails:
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

            str_web = final_web if final_web else ""
            str_fb = final_fb if final_fb else ""
            str_email = " - ".join(final_emails[:2]) if final_emails else ""
            str_phone = " - ".join(final_phones[:2]) if final_phones else ""
            
            if not final_web and not final_emails and not final_phones and not final_fb:
                print("  🤷‍♂️ Không tìm thấy thông tin liên hệ của công ty này.")

            # ==============================================================
            # ⭐ BƯỚC 4: CHẠY LỆNH UPDATE LƯU DB
            # ==============================================================
            update_sql = text(f"""
                UPDATE {DB_CONFIG['table']}
                SET website = :web, emails = :email, so_dien_thoai = :phone, facebook = :fb, da_quet_deep = 1
                WHERE ten_cong_ty = :name
            """)
            
            try:
                with engine.begin() as conn:
                    conn.execute(update_sql, {
                        "web": str_web, 
                        "email": str_email, 
                        "phone": str_phone, 
                        "fb": str_fb,
                        "name": company_name
                    })
                print(f"  💾 Đã lưu DB: {str_phone} | {str_email}")
                processed_companies.add(company_name)
            except Exception as db_e:
                print(f"  ❌ Ghi thất bại: {db_e}")
            
            time.sleep(3) 

        context.close()

if __name__ == "__main__":
    standalone_deep_search_update()