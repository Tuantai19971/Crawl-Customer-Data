import tkinter as tk
from tkinter import ttk, messagebox
import json
import os
import threading
import subprocess

CONFIG_FILE = 'config.json'

class CrawlerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Công cụ Thu thập Dữ liệu & Xuất Excel")
        self.root.geometry("600x650")
        self.root.configure(padx=20, pady=20)
        
        self.config = self.load_config()
        self.create_widgets()

    def load_config(self):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            messagebox.showerror("Lỗi", f"Không tìm thấy file {CONFIG_FILE}!")
            self.root.destroy()
            return {}

    def save_config(self):
        # Cập nhật từ UI vào biến config
        self.config['DB_CONFIG']['server'] = self.ent_server.get()
        self.config['DB_CONFIG']['database'] = self.ent_db.get()
        self.config['DB_CONFIG']['table'] = self.ent_table.get()
        self.config['TARGET_URL'] = self.ent_url.get()
        
        # Chuyển chuỗi cách nhau dấu phẩy thành List
        self.config['EXCLUDE_LIST'] = [x.strip() for x in self.ent_exclude.get().split(',') if x.strip()]
        self.config['TARGET_KEYWORDS'] = [x.strip() for x in self.ent_keywords.get().split(',') if x.strip()]
        
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.config, f, ensure_ascii=False, indent=4)
        messagebox.showinfo("Thành công", "Đã lưu cấu hình mới thành công!")

    def create_widgets(self):
        # --- KHU VỰC CẤU HÌNH DATABASE ---
        frame_db = ttk.LabelFrame(self.root, text="Cấu hình Database (SQL Server)")
        frame_db.pack(fill="x", pady=10)

        ttk.Label(frame_db, text="Server:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.ent_server = ttk.Entry(frame_db, width=50)
        self.ent_server.grid(row=0, column=1, padx=5, pady=5)
        self.ent_server.insert(0, self.config['DB_CONFIG'].get('server', ''))

        ttk.Label(frame_db, text="Database:").grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self.ent_db = ttk.Entry(frame_db, width=50)
        self.ent_db.grid(row=1, column=1, padx=5, pady=5)
        self.ent_db.insert(0, self.config['DB_CONFIG'].get('database', ''))

        ttk.Label(frame_db, text="Table:").grid(row=2, column=0, padx=5, pady=5, sticky="w")
        self.ent_table = ttk.Entry(frame_db, width=50)
        self.ent_table.grid(row=2, column=1, padx=5, pady=5)
        self.ent_table.insert(0, self.config['DB_CONFIG'].get('table', ''))

        # --- KHU VỰC CẤU HÌNH SCRAPE ---
        frame_scrape = ttk.LabelFrame(self.root, text="Cấu hình Dữ liệu Thu thập")
        frame_scrape.pack(fill="x", pady=10)

        ttk.Label(frame_scrape, text="URL cần quét:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.ent_url = ttk.Entry(frame_scrape, width=50)
        self.ent_url.grid(row=0, column=1, padx=5, pady=5)
        self.ent_url.insert(0, self.config.get('TARGET_URL', ''))

        ttk.Label(frame_scrape, text="Từ khóa ngành\n(cách nhau dấu phẩy):").grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self.ent_keywords = ttk.Entry(frame_scrape, width=50)
        self.ent_keywords.grid(row=1, column=1, padx=5, pady=5)
        self.ent_keywords.insert(0, ", ".join(self.config.get('TARGET_KEYWORDS', [])))

        ttk.Label(frame_scrape, text="Từ khóa loại trừ\n(cách nhau dấu phẩy):").grid(row=2, column=0, padx=5, pady=5, sticky="w")
        self.ent_exclude = ttk.Entry(frame_scrape, width=50)
        self.ent_exclude.grid(row=2, column=1, padx=5, pady=5)
        self.ent_exclude.insert(0, ", ".join(self.config.get('EXCLUDE_LIST', [])))

        # Nút Lưu cấu hình
        btn_save = tk.Button(self.root, text="💾 Lưu Cấu Hình", bg="#e0e0e0", command=self.save_config)
        btn_save.pack(pady=10)

        # --- KHU VỰC ĐIỀU KHIỂN CHẠY TOOL ---
        frame_actions = ttk.LabelFrame(self.root, text="Điều khiển (Chạy theo thứ tự từ trên xuống)")
        frame_actions.pack(fill="x", pady=10)

        # Sử dụng grid để bố trí các nút lớn
        btn_scrape = tk.Button(frame_actions, text="1. LẤY DATA (dongnaitw_to_sql.py)", bg="#4CAF50", fg="white", font=('Arial', 10, 'bold'), height=2, command=lambda: self.run_script('dongnaitw_to_sql.py'))
        btn_scrape.pack(fill="x", padx=10, pady=5)

        btn_deep = tk.Button(frame_actions, text="2. CHẠY DEEP SEARCH (auto_deep.py)", bg="#2196F3", fg="white", font=('Arial', 10, 'bold'), height=2, command=lambda: self.run_script('auto_deep.py'))
        btn_deep.pack(fill="x", padx=10, pady=5)

        btn_export = tk.Button(frame_actions, text="3. XUẤT EXCEL (dongnaitw_export_excel.py)", bg="#FF9800", fg="white", font=('Arial', 10, 'bold'), height=2, command=lambda: self.run_script('dongnaitw_export_excel.py'))
        btn_export.pack(fill="x", padx=10, pady=5)

    def run_script(self, script_name):
        if not os.path.exists(script_name):
            messagebox.showerror("Lỗi", f"Không tìm thấy file {script_name} trong thư mục hiện tại!")
            return
            
        # Đảm bảo cấu hình mới nhất đã được lưu xuống file trước khi chạy tool
        self.save_config()
        
        # Mở một luồng (thread) mới để giao diện không bị đơ khi tool chạy
        def thread_task():
            # Mở một cửa sổ CMD mới chạy tool, thêm /k để cửa sổ không tự tắt khi có lỗi
            os.system(f'start cmd /c "python {script_name} & echo. & echo ================================ & echo DA CHAY XONG! Bam phim bat ky de thoat... & pause >nul"')
        
        threading.Thread(target=thread_task, daemon=True).start()

if __name__ == "__main__":
    root = tk.Tk()
    app = CrawlerApp(root)
    root.mainloop()