import pandas as pd
from sqlalchemy import create_engine
import urllib.parse
import os
from datetime import datetime
from openpyxl import load_workbook
from openpyxl.utils.dataframe import dataframe_to_rows
import numpy as np
import json
import os

# ==================== Cấu hình cơ sở dữ liệu ====================
try:
    with open('config.json', 'r', encoding='utf-8') as f:
        config = json.load(f)
    DB_CONFIG = config['DB_CONFIG']
except FileNotFoundError:
    print("❌ Lỗi: Không tìm thấy file config.json!")
    exit()       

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

def extract_city_country(address):
    """
    Hàm xử lý cắt chuỗi để lấy city (Tỉnh/Thành phố) và country (Quốc gia) từ địa chỉ
    """
    if pd.isna(address) or str(address).strip() == "":
        return "", "Việt Nam" # Trả về mặc định nếu không có địa chỉ
    
    parts = [p.strip() for p in str(address).split(',')]
    
    country = "Việt Nam" # Mặc định
    city = ""
    
    if len(parts) > 0:
        last_part = parts[-1].lower()
        # Nếu phần cuối cùng có chứa chữ "việt nam" hoặc "vietnam"
        if "việt nam" in last_part or "vietnam" in last_part:
            country = parts[-1].title()
            if len(parts) > 1:
                city = parts[-2] # Thành phố là phần tử áp chót
        else:
            # Nếu phần cuối không phải Việt Nam, mặc định phần cuối là Thành Phố
            city = parts[-1]
            country = "Việt Nam"
            
    return city, country

def export_data_to_excel():
    print(f"📥 Đang kết nối đến Database [{DB_CONFIG['database']}]...")
    engine = get_db_engine()
    
    try:
        # 1. Lấy dữ liệu từ Database
        query = f"SELECT * FROM {DB_CONFIG['table']}"
        print(f"🔄 Đang đọc dữ liệu từ bảng [{DB_CONFIG['table']}]...")
        df = pd.read_sql(query, engine)
        
        if df.empty:
            print("⚠️ Bảng không có dữ liệu để xuất!")
            return

        # 2. Tạo DataFrame mới để Map dữ liệu theo yêu cầu
        print("⚙️ Đang xử lý và Mapping dữ liệu...")
        mapped_df = pd.DataFrame()
        
        mapped_df['name'] = df['ten_cong_ty'] if 'ten_cong_ty' in df.columns else ""
        mapped_df['address'] = df['dia_chi'] if 'dia_chi' in df.columns else ""
        mapped_df['phone'] = df['so_dien_thoai'] if 'so_dien_thoai' in df.columns else ""
        mapped_df['email'] = df['emails'] if 'emails' in df.columns else ""
        mapped_df['website'] = df['website'] if 'website' in df.columns else ""
        mapped_df['description'] = df['nganh_nghe'] if 'nganh_nghe' in df.columns else ""
        mapped_df['industry'] = df['industry'] if 'industry' in df.columns else ""
        # Mapping cột Trạng thái (0: Ngưng hoạt động, 1: Đang hoạt động)
        if 'trang_thai' in df.columns:
            mapped_df['status'] = df['trang_thai'].apply(
                lambda x: "Đang hoạt động" if str(x) == "1" else ("Ngưng hoạt động" if str(x) == "0" else "")
            )
        else:
            mapped_df['status'] = "Đang hoạt động"
        
        # Gán giá trị mặc định
        mapped_df['source'] = "vicofa.org.vn"
        
        # Xử lý cắt City và Country bằng hàm lambda
        mapped_df[['city', 'country']] = mapped_df.apply(
            lambda row: extract_city_country(row['address']), axis=1, result_type='expand'
        )

        # Xử lý dữ liệu Null/NaN thành chuỗi rỗng để file Excel không bị lỗi chữ "NaN"
        mapped_df = mapped_df.fillna("")

        # Đảm bảo thứ tự cột xuất ra chuẩn theo đúng list bạn yêu cầu
        # (Nếu thứ tự cột trong file mẫu.xlsx khác, bạn hãy đảo vị trí các chữ trong mảng này nhé)
        columns_order = [
            'name', 'address', 'phone', 'email', 'website', 
            'description', 'source', 'industry', 'city', 'country', 'status'
        ]
        mapped_df = mapped_df[columns_order]

        # 3. Mở file mẫu.xlsx và chèn dữ liệu
        current_file_name = os.path.basename(__file__)
        prefix = current_file_name.split("_")[0]
        template_file = "mẫu.xlsx"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = f"Export/{prefix}_{timestamp}.xlsx"
        
        if not os.path.exists(template_file):
            print(f"❌ LỖI: Không tìm thấy file '{template_file}' trong thư mục hiện tại!")
            print(f"⚠️ Vui lòng copy file '{template_file}' vào cùng thư mục với script này.")
            return

        print(f"📝 Đang ghi {len(mapped_df)} dòng dữ liệu vào form mẫu...")
        
        # Load workbook mẫu
        workbook = load_workbook(template_file)
        # Giả định dữ liệu sẽ ghi vào Sheet đầu tiên (hoặc sheet đang Active)
        sheet = workbook.active
        
        # Lấy số dòng bắt đầu ghi (giả sử file mẫu có 1 dòng tiêu đề (Header), ta bắt đầu ghi từ dòng số 2)
        start_row = 2 
        
        # Đổ dữ liệu từ Pandas sang Excel từng dòng một
        for r_idx, row in enumerate(dataframe_to_rows(mapped_df, index=False, header=False), start_row):
            for c_idx, value in enumerate(row, 1):
                # Ghi giá trị vào ô, giữ nguyên hoàn toàn định dạng của cột đó trong file mẫu
                sheet.cell(row=r_idx, column=c_idx, value=value)

        # Lưu thành file mới để không làm hỏng file mẫu.xlsx gốc
        workbook.save(output_file)
        print(f"✅ XUẤT THÀNH CÔNG! File hoàn chỉnh được lưu tại:\n👉 {os.path.abspath(output_file)}")
        
    except Exception as e:
        print(f"❌ Có lỗi xảy ra trong quá trình xuất dữ liệu: {e}")

if __name__ == "__main__":
    export_data_to_excel()