import os
import sys
import time
import threading
import subprocess
import webbrowser
from typing import Dict, List, Optional, Tuple, Any

import customtkinter as ctk
from tkinter import messagebox, filedialog, TclError

from core.browser_detector import BrowserDetector, BrowserInfo
from core.bookmark_engine import BookmarkEngine, BookmarkTree
from core.tabs_engine import TabsEngine, OpenTab
from core.backup_manager import BackupManager
from core.desktop_integration import APP_VERSION, resource_path
from core.diagnostics import create_app_logger, format_sync_failure

# Set theme appearance
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Consistent High-Contrast Adaptive Theme Colors: (Light Mode, Dark Mode)
C_CONTAINER_BG     = ("#ffffff", "#131b2e")
C_CONTAINER_BORDER = ("#cbd5e1", "#1e293b")
C_CARD_BG          = ("#f8fafc", "#1e293b")
C_CARD_BORDER      = ("#cbd5e1", "#334155")
C_CARD_DISABLED    = ("#f1f5f9", "#0f172a")
C_SUB_BAR_BG       = ("#f1f5f9", "#0b1329")
C_SCROLL_BG        = ("#f8fafc", "#0b1329")

C_TEXT_MAIN        = ("#0f172a", "#f8fafc")
C_TEXT_MUTED       = ("#475569", "#94a3b8")
C_TEXT_BLUE        = ("#0369a1", "#38bdf8")
C_TEXT_PURPLE      = ("#6d28d9", "#a78bfa")
C_TEXT_GREEN       = ("#047857", "#4ade80")
C_TEXT_AMBER       = ("#b45309", "#fbbf24")
C_TEXT_RED         = ("#b91c1c", "#f87171")

C_BTN_SEC_BG       = ("#e2e8f0", "#334155")
C_BTN_SEC_HOVER    = ("#cbd5e1", "#475569")
C_BTN_SEC_TEXT     = ("#0f172a", "#f8fafc")

C_TEXTBOX_BG       = ("#ffffff", "#1e293b")
C_EDGE_HOVER       = ("#0284c7", "#075985")  # 边缘拖拽热区悬停高亮

# 预览/日志分隔条：默认与限制高度（像素）
LOG_CONSOLE_DEFAULT_H = 170  # 日志框默认高度（由原 105 调高，首屏可见更多日志行）
LOG_CONSOLE_MIN_H     = 96   # 拖拽时日志框下限（保证状态栏 + 数行日志）
TABVIEW_MIN_H         = 180  # 拖拽时标签区（含差异预览）保留的最小高度

class MainWindow(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title(f"多浏览器标签与书签一键同步工具 (Multi-Browser Sync Master) v{APP_VERSION}")
        # 默认窗口加高（870 → 最高 1000，按屏幕高度自适应），
        # 让差异预览框与日志框首屏可见更多内容。
        # 以 CTk 设计单位计算（除以窗口缩放倍率），高 DPI 缩放下也不超出屏幕。
        try:
            scaling = self._get_window_scaling() or 1.0
        except Exception:
            scaling = 1.0
        default_h = int(max(750, min(1040, self.winfo_screenheight() / scaling - 80)))
        self.geometry(f"1160x{default_h}")
        self.minsize(1020, 750)
        self._ui_ready = False
        self._last_win_size = None

        # Core engines
        self.detector = BrowserDetector()
        self.backup_mgr = BackupManager()
        self.browsers: Dict[str, BrowserInfo] = {}
        self.logger = None
        self.log_path = None
        self.log_init_error = None
        try:
            self.logger, self.log_path = create_app_logger()
        except OSError as error:
            self.log_init_error = str(error)

        # Source Selection State
        self.source_key_var = ctk.StringVar(value="edge")
        self.source_profile_id_var = ctk.StringVar(value="Default")
        self.source_profile_dropdown: Optional[ctk.CTkOptionMenu] = None
        self.source_summary_lbl: Optional[ctk.CTkLabel] = None

        # Target Selection State: Maps 'browser_key::profile_id' -> ctk.BooleanVar
        self.target_item_vars: Dict[str, ctk.BooleanVar] = {}
        self.target_cards_container = None

        # Sync Mode & Backup Options
        self.sync_mode_var = ctk.StringVar(value="overwrite")
        self.enable_backup_var = ctk.BooleanVar(value=True) # User requested option to toggle backup
        
        # Tabs State
        self.extracted_tabs: List[OpenTab] = []
        self.tab_checkbox_vars: List[ctk.BooleanVar] = []

        # Backups Selection State: Maps snapshot_id -> ctk.BooleanVar (for batch deletion)
        self.backup_select_vars: Dict[str, ctk.BooleanVar] = {}

        # Build UI layout
        self._build_header()
        self._build_selection_area()
        self._build_log_console()
        self._build_tabs_view()
        self.bind("<Configure>", self._on_window_configure)
        self.log(f'程序启动 v{APP_VERSION}，日志文件: {self.log_path or self.log_init_error}')

        # 不再启用托盘长驻：仅设置窗口图标，关闭窗口即退出程序。
        try:
            self.iconbitmap(str(resource_path('app.ico')))
        except Exception as error:
            self.log(f"❌ 窗口图标加载失败: {error}")
        self.protocol('WM_DELETE_WINDOW', self._exit_application)

        # Initial scan
        self.after(100, self.refresh_all_browsers)

    def _build_header(self):
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.pack(fill="x", padx=20, pady=(15, 8))

        # Title & Subtitle
        title_box = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_box.pack(side="left")

        title_lbl = ctk.CTkLabel(
            title_box, 
            text=f"🚀 多浏览器一键同步大师 v{APP_VERSION}", 
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=C_TEXT_MAIN
        )
        title_lbl.pack(anchor="w")

        sub_lbl = ctk.CTkLabel(
            title_box, 
            text="支持 Edge · Chrome · Brave · Firefox【多账号/多配置】书签与会话标签页一键对齐与备份管理",
            font=ctk.CTkFont(size=12),
            text_color=C_TEXT_BLUE
        )
        sub_lbl.pack(anchor="w")

        # Top Buttons
        btn_box = ctk.CTkFrame(header_frame, fg_color="transparent")
        btn_box.pack(side="right")

        self.help_btn = ctk.CTkButton(
            btn_box,
            text="❓",
            width=36,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=self.show_help
        )
        self.help_btn.pack(side="left", padx=4)

        self.refresh_btn = ctk.CTkButton(
            btn_box, 
            text="🔄 重新扫描", 
            width=95,
            command=self.refresh_all_browsers
        )
        self.refresh_btn.pack(side="left", padx=4)

        self.backup_folder_btn = ctk.CTkButton(
            btn_box, 
            text="📁 打开备份目录", 
            width=110,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=self.open_backup_directory
        )
        self.backup_folder_btn.pack(side="left", padx=4)

        self.theme_btn = ctk.CTkButton(
            btn_box, 
            text="🌗 切换深色/浅色", 
            width=115,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=self.toggle_theme
        )
        self.theme_btn.pack(side="left", padx=4)

    def show_help(self):
        """打开帮助文档"""
        import os
        help_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "帮助.md")
        if os.path.exists(help_file):
            try:
                os.startfile(help_file)
            except Exception:
                messagebox.showerror("打开帮助失败", f"无法打开帮助文件：\n{help_file}")
        else:
            messagebox.showwarning("帮助文件不存在", f"未找到帮助文件：\n{help_file}")

    def _exit_application(self):
        if self.sync_bm_btn.cget('state') == 'disabled':
            messagebox.showinfo("正在同步", "书签正在同步，请等待完成后再退出。")
            return
        self.destroy()

    def destroy(self):
        logger = getattr(self, 'logger', None)
        if logger is not None:
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)
        super().destroy()

    def _build_selection_area(self):
        container = ctk.CTkFrame(
            self, 
            corner_radius=10, 
            fg_color=C_CONTAINER_BG, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        container.pack(fill="x", padx=20, pady=5)

        # 1. Source Section
        src_head = ctk.CTkFrame(container, fg_color="transparent")
        src_head.pack(fill="x", padx=15, pady=(10, 4))

        ctk.CTkLabel(
            src_head, 
            text="🌟 第一步：选择【基准源浏览器与具体登录账号】（其它浏览器与账号均以此内容为准）", 
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=C_TEXT_BLUE
        ).pack(side="left")

        # Source Browser Selector Cards
        self.source_cards_frame = ctk.CTkFrame(container, fg_color="transparent")
        self.source_cards_frame.pack(fill="x", padx=15, pady=2)

        # Source Profile Sub-Selector Bar
        self.source_profile_bar = ctk.CTkFrame(
            container, 
            fg_color=C_SUB_BAR_BG, 
            corner_radius=6, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        self.source_profile_bar.pack(fill="x", padx=15, pady=(4, 8))

        ctk.CTkLabel(
            self.source_profile_bar, 
            text="👤 选择具体基准账号 / 配置文件:", 
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C_TEXT_MAIN
        ).pack(side="left", padx=(12, 8), pady=6)

        self.source_profile_dropdown = ctk.CTkOptionMenu(
            self.source_profile_bar,
            values=["加载中..."],
            width=420,
            command=self._on_source_profile_dropdown_changed
        )
        self.source_profile_dropdown.pack(side="left", padx=5, pady=6)

        self.source_summary_lbl = ctk.CTkLabel(
            self.source_profile_bar,
            text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C_TEXT_GREEN
        )
        self.source_summary_lbl.pack(side="left", padx=15, pady=6)

        # 2. Target Section
        tgt_head = ctk.CTkFrame(container, fg_color="transparent")
        tgt_head.pack(fill="x", padx=15, pady=(8, 4))

        ctk.CTkLabel(
            tgt_head, 
            text="🎯 第二步：勾选【目标同步浏览器账号】（可跨浏览器同步，也可同浏览器多账号互相同步）", 
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=C_TEXT_PURPLE
        ).pack(side="left")

        quick_btns = ctk.CTkFrame(tgt_head, fg_color="transparent")
        quick_btns.pack(side="right")

        self.close_running_btn = ctk.CTkButton(
            quick_btns,
            text="🛑 一键关闭运行中的浏览器",
            width=165,
            height=25,
            fg_color="#dc2626",
            hover_color="#b91c1c",
            text_color="#ffffff",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.close_all_running_browsers
        )
        self.close_running_btn.pack(side="right", padx=5)

        ctk.CTkButton(
            quick_btns,
            text="全选",
            width=45,
            height=25,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            font=ctk.CTkFont(size=11),
            command=lambda: self.set_all_targets(True)
        ).pack(side="right", padx=2)

        ctk.CTkButton(
            quick_btns,
            text="全不选",
            width=55,
            height=25,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            font=ctk.CTkFont(size=11),
            command=lambda: self.set_all_targets(False)
        ).pack(side="right", padx=2)

        # Target Items Container
        self.target_cards_container = ctk.CTkScrollableFrame(
            container, 
            height=135, 
            corner_radius=6, 
            fg_color=C_SCROLL_BG,
            border_width=1,
            border_color=C_CONTAINER_BORDER
        )
        self.target_cards_container.pack(fill="x", padx=15, pady=(2, 10))

    def _build_tabs_view(self):
        self.tabview = ctk.CTkTabview(self, corner_radius=10)
        self.tabview.pack(fill="both", expand=True, padx=20, pady=(8, 5))

        self.tab_bookmarks = self.tabview.add("📚 书签 / 收藏夹一键同步")
        self.tab_sessions = self.tabview.add("🌐 当前打开标签页同步")
        self.tab_backups = self.tabview.add("🛡️ 备份管理与一键还原")

        self._build_bookmarks_tab()
        self._build_sessions_tab()
        self._build_backups_tab()
        self._build_edge_handles()

    def _build_bookmarks_tab(self):
        tab = self.tab_bookmarks

        # Action Bar
        action_bar = ctk.CTkFrame(tab, fg_color="transparent")
        action_bar.pack(fill="x", padx=10, pady=(10, 8))

        # Sync Mode & Backup Checkbox Box
        left_box = ctk.CTkFrame(action_bar, fg_color=C_CONTAINER_BG, border_width=1, border_color=C_CONTAINER_BORDER)
        left_box.pack(side="left", padx=5)

        ctk.CTkLabel(left_box, text="同步策略:", font=ctk.CTkFont(weight="bold"), text_color=C_TEXT_MAIN).pack(side="left", padx=(10, 5), pady=7)

        ctk.CTkRadioButton(
            left_box, 
            text="⚡ 全量覆盖对齐", 
            variable=self.sync_mode_var, 
            value="overwrite",
            text_color=C_TEXT_MAIN
        ).pack(side="left", padx=8, pady=7)

        ctk.CTkRadioButton(
            left_box, 
            text="➕ 增量追加合并", 
            variable=self.sync_mode_var, 
            value="merge",
            text_color=C_TEXT_MAIN
        ).pack(side="left", padx=8, pady=7)

        # Backup Toggle Checkbox (User Feature Request)
        ctk.CTkCheckBox(
            left_box,
            text="🛡️ 同步前自动创建快照备份",
            variable=self.enable_backup_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C_TEXT_BLUE
        ).pack(side="left", padx=(12, 10), pady=7)

        # Buttons
        btn_action_box = ctk.CTkFrame(action_bar, fg_color="transparent")
        btn_action_box.pack(side="right")

        self.preview_bm_btn = ctk.CTkButton(
            btn_action_box,
            text="🔍 比对差异预览",
            width=130,
            height=34,
            fg_color="#0284c7",
            hover_color="#0369a1",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.preview_bookmark_sync
        )
        self.preview_bm_btn.pack(side="left", padx=5)

        self.sync_bm_btn = ctk.CTkButton(
            btn_action_box,
            text="🚀 一键同步书签",
            width=130,
            height=34,
            fg_color="#10b981",
            hover_color="#059669",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.execute_bookmark_sync
        )
        self.sync_bm_btn.pack(side="left", padx=5)

        # Preview Output Box
        preview_box = ctk.CTkFrame(
            tab, 
            corner_radius=8, 
            fg_color=C_CONTAINER_BG, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        preview_box.pack(fill="both", expand=True, padx=10, pady=5)
        self.bm_preview_box = preview_box

        self.bm_preview_text = ctk.CTkTextbox(
            preview_box, 
            font=ctk.CTkFont(family="Consolas", size=13),
            fg_color=C_TEXTBOX_BG,
            text_color=C_TEXT_MAIN,
            wrap="none"
        )
        self.bm_preview_text.pack(fill="both", expand=True, padx=10, pady=10)
        self.bm_preview_text.insert("end", "点击上方【🔍 比对差异预览】按钮，即可计算基准源账号与勾选的各目标账号书签的增减对齐情况。")

    def _build_sessions_tab(self):
        tab = self.tab_sessions

        ctrl_bar = ctk.CTkFrame(tab, fg_color="transparent")
        ctrl_bar.pack(fill="x", padx=10, pady=(10, 8))

        ctk.CTkButton(
            ctrl_bar,
            text="🔄 重新提取当前基准标签",
            width=170,
            command=self.extract_source_tabs
        ).pack(side="left", padx=5)

        ctk.CTkButton(
            ctrl_bar,
            text="全选",
            width=55,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=lambda: self.set_all_tabs(True)
        ).pack(side="left", padx=2)

        ctk.CTkButton(
            ctrl_bar,
            text="全不选",
            width=65,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=lambda: self.set_all_tabs(False)
        ).pack(side="left", padx=2)

        self.tab_stats_lbl = ctk.CTkLabel(
            ctrl_bar, 
            text="未提取标签", 
            font=ctk.CTkFont(size=12),
            text_color=C_TEXT_MUTED
        )
        self.tab_stats_lbl.pack(side="left", padx=15)

        # Action Buttons
        act_box = ctk.CTkFrame(ctrl_bar, fg_color="transparent")
        act_box.pack(side="right")

        ctk.CTkButton(
            act_box,
            text="🚀 在目标浏览器中直接打开",
            width=165,
            height=32,
            fg_color="#3b82f6",
            hover_color="#2563eb",
            command=self.launch_tabs_in_targets
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            act_box,
            text="📁 保存为会话书签组",
            width=140,
            height=32,
            fg_color="#8b5cf6",
            hover_color="#7c3aed",
            command=self.save_tabs_as_bookmarks
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            act_box,
            text="📑 导出便签网页",
            width=115,
            height=32,
            fg_color="#059669",
            hover_color="#047857",
            command=self.export_tabs_html
        ).pack(side="left", padx=4)

        # Scrollable Tabs List
        self.tabs_scroll_frame = ctk.CTkScrollableFrame(
            tab, 
            corner_radius=8, 
            fg_color=C_CONTAINER_BG, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        self.tabs_scroll_frame.pack(fill="both", expand=True, padx=10, pady=5)

    def _build_backups_tab(self):
        tab = self.tab_backups

        # Top Bar with Batch Delete & Clear All Buttons (User Feature Request)
        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.pack(fill="x", padx=10, pady=(10, 8))

        ctk.CTkLabel(
            bar, 
            text="仅保留最近一次成功备份（新备份完成后替换旧备份）",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=C_TEXT_MAIN
        ).pack(side="left", padx=5)

        btn_box = ctk.CTkFrame(bar, fg_color="transparent")
        btn_box.pack(side="right")

        self.delete_selected_backup_btn = ctk.CTkButton(
            btn_box,
            text="🗑️ 删除勾选快照",
            width=120,
            height=30,
            fg_color="#b91c1c",
            hover_color="#991b1b",
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.delete_selected_backups
        )
        self.delete_selected_backup_btn.pack(side="left", padx=4)

        self.delete_all_backup_btn = ctk.CTkButton(
            btn_box,
            text="🧹 清空全部备份",
            width=115,
            height=30,
            fg_color="#dc2626",
            hover_color="#b91c1c",
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.delete_all_backups
        )
        self.delete_all_backup_btn.pack(side="left", padx=4)

        ctk.CTkButton(
            btn_box,
            text="🔄 刷新列表",
            width=90,
            height=30,
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=self.refresh_backups_list
        ).pack(side="left", padx=4)

        self.backups_scroll_frame = ctk.CTkScrollableFrame(
            tab, 
            corner_radius=8, 
            fg_color=C_CONTAINER_BG, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        self.backups_scroll_frame.pack(fill="both", expand=True, padx=10, pady=5)

    def _build_log_console(self):
        bottom_frame = ctk.CTkFrame(
            self, 
            height=LOG_CONSOLE_DEFAULT_H, 
            corner_radius=8, 
            fg_color=C_CONTAINER_BG, 
            border_width=1, 
            border_color=C_CONTAINER_BORDER
        )
        bottom_frame.pack(side="bottom", fill="x", padx=20, pady=(5, 12))
        # 高度改由分隔条拖拽控制，内部日志框自动填满剩余空间
        bottom_frame.pack_propagate(False)
        self.bottom_frame = bottom_frame

        header_bar = ctk.CTkFrame(bottom_frame, fg_color="transparent")
        header_bar.pack(fill="x", padx=10, pady=(5, 2))

        self.status_bar_lbl = ctk.CTkLabel(
            header_bar, 
            text="就绪", 
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=C_TEXT_BLUE
        )
        self.status_bar_lbl.pack(side="left")

        ctk.CTkButton(
            header_bar,
            text="清空日志",
            width=65,
            height=20,
            font=ctk.CTkFont(size=11),
            fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER,
            text_color=C_BTN_SEC_TEXT,
            command=self.clear_logs
        ).pack(side="right")

        ctk.CTkButton(
            header_bar, text="打开日志目录", width=100, height=20,
            font=ctk.CTkFont(size=11), fg_color=C_BTN_SEC_BG,
            hover_color=C_BTN_SEC_HOVER, text_color=C_BTN_SEC_TEXT,
            command=self.open_log_directory,
        ).pack(side="right", padx=5)

        self.log_text = ctk.CTkTextbox(
            bottom_frame, 
            height=120, 
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color=C_TEXTBOX_BG,
            text_color=C_TEXT_MAIN,
            wrap="none"
        )
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(0, 5))

    # ==================== 预览/日志 边缘拖拽调高 ====================

    def _build_edge_handles(self):
        """差异预览框下边缘、日志框上边缘各一条隐形拖拽热区。

        按住任一边缘上下拖动，两框高度此消彼长；双击恢复默认高度。
        悬停时边缘高亮、指针变为上下箭头，提示此处可拖拽。
        """
        self._edge_start_y = None
        self._edge_start_log_h = LOG_CONSOLE_DEFAULT_H

        preview_edge = ctk.CTkFrame(self.bm_preview_box, height=6, corner_radius=0,
                                    fg_color="transparent")
        preview_edge.place(relx=0.5, rely=1.0, anchor="s", relwidth=1.0)
        log_edge = ctk.CTkFrame(self.bottom_frame, height=6, corner_radius=0,
                                fg_color="transparent")
        log_edge.place(relx=0.5, rely=0.0, anchor="n", relwidth=1.0)
        self._preview_edge = preview_edge
        self._log_edge = log_edge

        for widget in (preview_edge, log_edge):
            self._edge_bind_recursive(widget)
            self._edge_cursor_recursive(widget)

    def _edge_bind_recursive(self, widget):
        widget.bind("<Button-1>", self._edge_press)
        widget.bind("<B1-Motion>", self._edge_drag)
        widget.bind("<ButtonRelease-1>", self._edge_release)
        widget.bind("<Double-Button-1>", self._edge_reset)
        widget.bind("<Enter>", self._edge_enter)
        widget.bind("<Leave>", self._edge_leave)
        for child in widget.winfo_children():
            self._edge_bind_recursive(child)

    def _edge_cursor_recursive(self, widget):
        try:
            widget.configure(cursor="size_ns")
        except Exception:
            pass
        for child in widget.winfo_children():
            self._edge_cursor_recursive(child)

    def _edge_of(self, widget):
        while widget is not None:
            if widget is getattr(self, "_preview_edge", None) or widget is getattr(self, "_log_edge", None):
                return widget
            widget = getattr(widget, "master", None)
        return None

    def _edge_enter(self, event):
        edge = self._edge_of(event.widget)
        if edge is not None:
            edge.configure(fg_color=C_EDGE_HOVER)

    def _edge_leave(self, event):
        edge = self._edge_of(event.widget)
        if edge is None:
            return
        x, y = edge.winfo_pointerxy()
        widget = edge.winfo_containing(x, y)
        while widget is not None:
            if widget is edge:
                return
            widget = getattr(widget, "master", None)
        edge.configure(fg_color="transparent")

    def _edge_press(self, event):
        self._edge_start_y = event.y_root
        self._edge_start_log_h = self.bottom_frame.winfo_height()

    def _edge_drag(self, event):
        if self._edge_start_y is None:
            return
        self.update_idletasks()
        chrome_h = (self.winfo_height() - self.tabview.winfo_height()
                    - self.bottom_frame.winfo_height())
        max_h = max(LOG_CONSOLE_MIN_H, self.winfo_height() - chrome_h - TABVIEW_MIN_H)
        new_h = self._edge_start_log_h - (event.y_root - self._edge_start_y)
        new_h = int(max(LOG_CONSOLE_MIN_H, min(max_h, new_h)))
        self.bottom_frame.configure(height=new_h)

    def _edge_release(self, _event=None):
        self._edge_start_y = None

    def _edge_reset(self, _event=None):
        self.bottom_frame.configure(height=LOG_CONSOLE_DEFAULT_H)
        self._edge_start_y = None

    def _on_window_configure(self, event=None):
        # 窗口缩小时自动压缩日志框，保住标签区（差异预览）的最小高度，
        # 避免小窗口下预览被挤没；窗口放大时日志框保持边缘拖拽设定值。
        if event is not None and event.widget is not self:
            return
        if not getattr(self, "_ui_ready", False):
            return
        if getattr(self, "tabview", None) is None or getattr(self, "_log_edge", None) is None:
            return
        size = (self.winfo_width(), self.winfo_height())
        if size == getattr(self, "_last_win_size", None):
            return
        self._last_win_size = size
        # 先刷新布局，避免读到窗口缩放前的旧高度
        self.update_idletasks()
        chrome_h = (self.winfo_height() - self.tabview.winfo_height()
                    - self.bottom_frame.winfo_height())
        max_h = int(self.winfo_height() - chrome_h - TABVIEW_MIN_H)
        if max_h < self.bottom_frame.winfo_height():
            self.bottom_frame.configure(height=max(LOG_CONSOLE_MIN_H, max_h))

    def log(self, message: str, exc_info=None):
        if self.logger is not None:
            self.logger.log(40 if exc_info else 20, message, exc_info=exc_info)
        t_str = time.strftime('%H:%M:%S')
        formatted = f"[{t_str}] {message}\n"
        def _do():
            try:
                self.log_text.insert("end", formatted)
                self.log_text.see("end")
            except Exception:
                pass
        if threading.current_thread() is threading.main_thread():
            _do()
        else:
            try:
                self.after(0, _do)
            except (RuntimeError, TclError):
                pass

    def open_log_directory(self):
        if self.log_path is None:
            messagebox.showerror("日志不可用", self.log_init_error or "未能创建日志文件")
            return
        os.startfile(str(self.log_path.parent))

    def report_callback_exception(self, exc_type, exc_value, exc_traceback):
        detail = f'{exc_type.__name__}: {exc_value}'
        self.log(f'❌ 界面操作发生异常: {detail}', exc_info=(exc_type, exc_value, exc_traceback))
        log_tip = f'\n\n详细日志：{self.log_path}' if self.log_path else ''
        messagebox.showerror("操作失败", detail + log_tip)

    def set_status(self, text: str, color_tuple=C_TEXT_BLUE):
        def _do():
            try:
                self.status_bar_lbl.configure(text=text, text_color=color_tuple)
            except Exception:
                pass
        if threading.current_thread() is threading.main_thread():
            _do()
        else:
            self.after(0, _do)

    def clear_logs(self):
        self.log_text.delete("1.0", "end")

    def toggle_theme(self):
        curr = ctk.get_appearance_mode()
        new_mode = "Light" if curr == "Dark" else "Dark"
        ctk.set_appearance_mode(new_mode)
        self.log(f"已切换主题模式为: {new_mode}")
        # Force re-render cards for instant theme refresh
        self._render_source_cards()
        self._render_target_accounts_matrix()

    def open_backup_directory(self):
        b_dir = self.backup_mgr.backup_dir
        if os.path.exists(b_dir):
            os.startfile(b_dir)
            self.log(f"已打开备份目录: {b_dir}")
        else:
            messagebox.showinfo("提示", "备份目录尚未生成")

    # ==================== Multi-Profile UI Handling ====================

    def refresh_all_browsers(self):
        def worker():
            try:
                self.set_status("正在扫描本地多浏览器与各独立账号...", C_TEXT_AMBER)
                self.browsers = self.detector.detect_all()
                def update_ui():
                    self._render_source_cards()
                    self._update_source_profile_dropdown()
                    self._render_target_accounts_matrix()
                    self.refresh_backups_list()
                    self.extract_source_tabs()
                    self.set_status("就绪：已刷新各浏览器最新数据与书签", C_TEXT_GREEN)
                    self.log("✅ 重新扫描完成：已更新所有浏览器及独立账号的最新书签数量与状态")
                    self._ui_ready = True
                self.after(0, update_ui)
            except Exception as e:
                err_msg = str(e)
                self.set_status(f"❌ 扫描遇到异常: {err_msg}", C_TEXT_RED)
                self.log(f"❌ 重新扫描异常: {err_msg}")
                self.after(0, lambda: setattr(self, "_ui_ready", True))
        threading.Thread(target=worker, daemon=True).start()

    def _render_source_cards(self):
        for w in self.source_cards_frame.winfo_children():
            w.destroy()

        src_key = self.source_key_var.get()
        installed_keys = [k for k, b in self.browsers.items() if b.installed]
        if src_key not in installed_keys and installed_keys:
            src_key = installed_keys[0]
            self.source_key_var.set(src_key)

        for key in ['edge', 'chrome', 'brave', 'firefox']:
            binfo = self.browsers.get(key)
            if not binfo:
                continue

            card = ctk.CTkFrame(
                self.source_cards_frame, 
                corner_radius=8, 
                fg_color=C_CARD_BG if binfo.installed else C_CARD_DISABLED,
                border_width=1,
                border_color=C_CARD_BORDER
            )
            card.pack(side="left", fill="both", expand=True, padx=4, pady=2)

            rb = ctk.CTkRadioButton(
                card, 
                text=binfo.display_name,
                variable=self.source_key_var,
                value=key,
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=C_TEXT_MAIN,
                state="normal" if binfo.installed else "disabled",
                command=self._on_source_browser_changed
            )
            rb.pack(anchor="w", padx=10, pady=(8, 2))

            status_str = "🟢 运行中" if binfo.is_running else ("⚪ 未运行" if binfo.installed else "❌ 未安装")
            status_color = C_TEXT_GREEN if binfo.is_running else (C_TEXT_MUTED if binfo.installed else C_TEXT_RED)
            
            p_count = len(binfo.profiles)
            info_text = f"{status_str} | {p_count} 个独立账号"
            ctk.CTkLabel(card, text=info_text, font=ctk.CTkFont(size=11), text_color=status_color).pack(anchor="w", padx=10, pady=(0, 6))

    def _update_source_profile_dropdown(self):
        src_key = self.source_key_var.get()
        binfo = self.browsers.get(src_key)
        if not binfo or not binfo.profiles:
            self.source_profile_dropdown.configure(values=["无可用账号配置"])
            self.source_profile_dropdown.set("无可用账号配置")
            self.source_summary_lbl.configure(text="")
            return

        options = [p['display_label'] for p in binfo.profiles]
        self.source_profile_dropdown.configure(values=options)

        curr_id = self.source_profile_id_var.get()
        matched = None
        for p in binfo.profiles:
            if p['id'] == curr_id:
                matched = p
                break
        if not matched:
            matched = binfo.profiles[0]
            self.source_profile_id_var.set(matched['id'])

        self.source_profile_dropdown.set(matched['display_label'])
        self.source_summary_lbl.configure(
            text=f"已选基准账号: {matched['name']} (包含 {matched['bookmark_count']:,} 个书签)"
        )

    def _on_source_browser_changed(self):
        src_key = self.source_key_var.get()
        binfo = self.browsers.get(src_key)
        if binfo and binfo.profiles:
            self.source_profile_id_var.set(binfo.profiles[0]['id'])
        self._update_source_profile_dropdown()
        self._render_target_accounts_matrix()
        self.extract_source_tabs()

    def _on_source_profile_dropdown_changed(self, choice: str):
        src_key = self.source_key_var.get()
        binfo = self.browsers.get(src_key)
        if not binfo:
            return

        for p in binfo.profiles:
            if p['display_label'] == choice:
                self.source_profile_id_var.set(p['id'])
                binfo.active_profile_id = p['id']
                self.source_summary_lbl.configure(
                    text=f"已选基准账号: {p['name']} (包含 {p['bookmark_count']:,} 个书签)"
                )
                self.log(f"基准源切换为: {binfo.display_name} -> {choice}")
                break

        self._render_target_accounts_matrix()
        self.extract_source_tabs()

    def _render_target_accounts_matrix(self):
        for w in self.target_cards_container.winfo_children():
            w.destroy()

        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()

        for key in ['edge', 'chrome', 'brave', 'firefox']:
            binfo = self.browsers.get(key)
            if not binfo or not binfo.installed:
                continue

            for prof in binfo.profiles:
                item_key = f"{key}::{prof['id']}"
                is_current_source = (key == src_key and prof['id'] == src_prof_id)

                if item_key not in self.target_item_vars:
                    self.target_item_vars[item_key] = ctk.BooleanVar(value=not is_current_source)

                row_frame = ctk.CTkFrame(
                    self.target_cards_container, 
                    corner_radius=6, 
                    fg_color=C_CARD_BG if not is_current_source else C_CARD_DISABLED,
                    border_width=1,
                    border_color=C_CARD_BORDER
                )
                row_frame.pack(fill="x", padx=4, pady=2)

                cb = ctk.CTkCheckBox(
                    row_frame,
                    text=f"{binfo.display_name}  ►  {prof['display_label']}",
                    variable=self.target_item_vars[item_key],
                    font=ctk.CTkFont(size=12, weight="bold" if not is_current_source else "normal"),
                    text_color=C_TEXT_MAIN,
                    state="disabled" if is_current_source else "normal"
                )
                cb.pack(side="left", padx=10, pady=6)

                if is_current_source:
                    ctk.CTkLabel(
                        row_frame, 
                        text="⭐ 当前基准源 (不可选为目标)", 
                        font=ctk.CTkFont(size=11, weight="bold"),
                        text_color=C_TEXT_BLUE
                    ).pack(side="right", padx=10)
                else:
                    running_str = "🟢 运行中" if binfo.is_running else "⚪ 空闲"
                    running_color = C_TEXT_AMBER if binfo.is_running else C_TEXT_GREEN
                    ctk.CTkLabel(
                        row_frame,
                        text=running_str,
                        font=ctk.CTkFont(size=11, weight="bold"),
                        text_color=running_color
                    ).pack(side="right", padx=10)

    def set_all_targets(self, select: bool):
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        current_src_item = f"{src_key}::{src_prof_id}"

        for k, v in self.target_item_vars.items():
            if k != current_src_item:
                v.set(select)

    def close_all_running_browsers(self):
        browsers = list(self.browsers.values())
        self.close_running_btn.configure(state='disabled')
        def worker():
            closed_count = 0
            failures = []
            try:
                running = self.detector.get_running_process_names(strict=True)
                for binfo in browsers:
                    if binfo and binfo.exe_name.lower() in running:
                        self.log(f'正在关闭 {binfo.display_name} ({binfo.exe_name}) 及后台进程...')
                        if self.detector.close_browser(binfo.exe_name):
                            closed_count += 1
                        else:
                            failures.append((binfo.display_name, self.detector.last_close_error))
                            self.log(f'❌ 关闭失败: {binfo.display_name}: {self.detector.last_close_error}')
            except Exception as error:
                failures.append(('检查浏览器进程', str(error)))
                self.log(f'❌ 关闭浏览器失败: {error}', exc_info=True)
            def finish():
                self.close_running_btn.configure(state='normal')
                self.refresh_all_browsers()
                if failures:
                    messagebox.showwarning('部分浏览器未能关闭', format_sync_failure(closed_count, failures, self.log_path))
                else:
                    messagebox.showinfo('关闭完成', f'已确认 {closed_count} 个浏览器的后台进程退出。' if closed_count else '当前所有浏览器均未在运行。')
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    # ==================== Bookmarks Sync Logic ====================

    def get_selected_target_items(self) -> List[Tuple[str, str, BrowserInfo, Dict[str, Any]]]:
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        src_item = f"{src_key}::{src_prof_id}"

        results = []
        for item_key, var in self.target_item_vars.items():
            if var.get() and item_key != src_item:
                parts = item_key.split("::")
                if len(parts) == 2:
                    bkey, pid = parts
                    binfo = self.browsers.get(bkey)
                    if binfo:
                        for p in binfo.profiles:
                            if p['id'] == pid:
                                results.append((bkey, pid, binfo, p))
                                break
        return results

    def preview_bookmark_sync(self):
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        src_browser = self.browsers.get(src_key)
        mode = self.sync_mode_var.get()
        enable_backup = self.enable_backup_var.get()
        if not src_browser:
            messagebox.showerror("错误", "未选择有效的基准源浏览器")
            return

        targets = self.get_selected_target_items()
        if not targets:
            messagebox.showwarning("提示", "请至少勾选一个目标同步账号！")
            return

        self.set_status("正在计算多账号书签差异比对...", C_TEXT_AMBER)
        self.bm_preview_text.delete("1.0", "end")
        self.bm_preview_text.insert("end", "⏳ 正在分析基准源书签树与各目标账号...\n")

        def calculate_preview():
            src_tree = BookmarkEngine.read_tree_from_browser(src_browser, profile_id=src_prof_id, strict=True)
            src_prof_info = next((p for p in src_browser.profiles if p['id'] == src_prof_id), None)
            src_name_str = src_prof_info['display_label'] if src_prof_info else src_prof_id

            output_lines = []
            output_lines.append(f"==================================================================")
            output_lines.append(f"  🌟 基准源账号: {src_browser.display_name} ► {src_name_str}")
            output_lines.append(f"  书签总数: {src_tree.total_urls():,} 个 | 目录层级: {src_tree.total_folders():,} 个")
            output_lines.append(f"  同步策略模式: {'⚡ 全量镜像覆盖（完全对齐）' if mode == 'overwrite' else '➕ 增量追加合并'}")
            output_lines.append(f"  快照备份保护: {'✅ 已开启（同步前自动备份）' if enable_backup else '⚠️ 已关闭（不创建备份）'}")
            output_lines.append(f"==================================================================\n")

            for bkey, pid, tgt_browser, tgt_prof in targets:
                tgt_tree = BookmarkEngine.read_tree_from_browser(tgt_browser, profile_id=pid)
                diff = BookmarkEngine.compare_trees(src_tree, tgt_tree)

                output_lines.append(f"------------------------------------------------------------------")
                output_lines.append(f"🎯 目标账号: {tgt_browser.display_name} ► {tgt_prof['display_label']}")
                output_lines.append(f"   当前书签项: {tgt_tree.total_urls():,} 个")
                output_lines.append(f"   相同保留项: {diff['shared_count']:,} 个")
                output_lines.append(f"   将新增同步: +{diff['to_add_count']:,} 个")
                if mode == 'overwrite':
                    output_lines.append(f"   将被移除项: -{diff['to_remove_count']:,} 个 (全量镜像模式)")
                    output_lines.append(f"   同步后总数: {src_tree.total_urls():,} 个 (完全与基准源对齐)")
                else:
                    output_lines.append(f"   将被移除项: 0 个 (增量保留原书签)")
                    output_lines.append(f"   同步后总数: {tgt_tree.total_urls() + diff['to_add_count']:,} 个")

                if diff['sample_adds']:
                    output_lines.append("   预览部分新增网址:")
                    for title, url in diff['sample_adds'][:4]:
                        output_lines.append(f"     + [{title[:25]}] -> {url[:60]}")
                output_lines.append("")

            output_lines.append("✅ 比对计算完成！确认无误后请点击【🚀 一键同步书签】执行同步。")
            full_text = "\n".join(output_lines)
            
            def update_ui():
                self.bm_preview_text.delete("1.0", "end")
                self.bm_preview_text.insert("end", full_text)
                self.set_status("差异比对计算完成", C_TEXT_GREEN)
                self.log(f"书签比对完成: 基准账号对比 {len(targets)} 个目标账号")
            self.after(0, update_ui)

        def worker():
            try:
                calculate_preview()
            except Exception as error:
                error_text = str(error)
                self.log(f"❌ 书签比对失败: {error_text}")
                self.set_status("书签比对失败", C_TEXT_RED)
                self.after(0, lambda: messagebox.showerror("书签比对失败", error_text))

        threading.Thread(target=worker, daemon=True).start()

    def execute_bookmark_sync(self):
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        src_browser = self.browsers.get(src_key)
        targets = self.get_selected_target_items()
        mode = self.sync_mode_var.get()
        enable_backup = self.enable_backup_var.get()

        if not src_browser:
            messagebox.showerror("错误", "未选择有效的基准源浏览器")
            return
        
        if not targets:
            messagebox.showwarning("提示", "请至少勾选一个目标同步账号！")
            return

        try:
            running_names = self.detector.get_running_process_names(strict=True)
        except OSError as error:
            self.log(f'❌ 同步前检查失败: {error}', exc_info=True)
            messagebox.showerror("无法同步", str(error))
            return
        running_browsers = {tgt_b.display_name for _, _, tgt_b, _ in targets
                            if tgt_b.exe_name.lower() in running_names}
        if running_browsers:
            msg = f"检测到以下目标浏览器正在运行：\n{', '.join(running_browsers)}\n\n由于浏览器运行时会锁定书签数据库并覆盖外部更改，必须先关闭它们。\n\n是否立即自动关闭这些浏览器并开始同步？"
            ans = messagebox.askyesno("提示：目标浏览器正在运行", msg)
            if not ans:
                return

        src_prof = next((p for p in src_browser.profiles if p['id'] == src_prof_id), None)
        src_desc = f"{src_browser.display_name} ({src_prof['name'] if src_prof else src_prof_id})"
        target_descs = [f"{b.display_name} ({p['name']})" for _, _, b, p in targets]

        mode_desc = "【全量镜像覆盖】" if mode == "overwrite" else "【增量追加合并】"
        backup_tip = "已勾选：将在同步前创建快照；成功后仅保留这一次备份。" if enable_backup else "⚠️ 未勾选备份：将直接执行写入！"
        
        confirm = messagebox.askokcancel(
            "确认执行多账号书签同步", 
            f"基准源账号: {src_desc}\n目标同步账号: {', '.join(target_descs)}\n同步模式: {mode_desc}\n\n{backup_tip}\n\n是否继续？"
        )
        if not confirm:
            return

        self.set_status("正在执行多账号书签同步...", C_TEXT_AMBER)
        self.sync_bm_btn.configure(state="disabled")

        def worker():
            snapshot_id = None
            success_count = 0
            fail_count = 0
            fatal_error = None
            failures = []
            try:
                # Close only after both user confirmations; wait for background
                # processes before reading or writing any bookmarks.
                for exe_name in {b.exe_name for _, _, b, _ in targets if b.display_name in running_browsers}:
                    self.log(f'正在关闭 {exe_name} 及其后台进程，并等待进程完全退出...')
                    if not self.detector.close_browser(exe_name):
                        raise OSError(f'{exe_name} 未能完全退出。\n{self.detector.last_close_error}')
                # Read the source successfully before modifying any target.
                src_tree = BookmarkEngine.read_tree_from_browser(src_browser, profile_id=src_prof_id, strict=True)
                if enable_backup:
                    self.log("正在创建同步前安全快照备份（包含本地与账号书签）...")
                    snapshot_id = self.backup_mgr.create_snapshot(
                        self.browsers, f"书签同步({mode})", src_desc, target_descs
                    )
                    self.log(f"已创建快照备份: {snapshot_id}")
                else:
                    self.log("[跳过备份] 用户未勾选创建备份选项")

                for bkey, pid, tgt_browser, tgt_prof in targets:
                    try:
                        if tgt_browser.exe_name.lower() in self.detector.get_running_process_names(strict=True):
                            raise OSError(f"{tgt_browser.exe_name} 后台进程仍在运行或已重新启动。关闭窗口不代表后台进程退出，请在任务管理器中结束该浏览器的进程后重试。")
                        self.log(f"正在向 {tgt_browser.display_name} ► {tgt_prof['display_label']} 写入书签 ({mode_desc})...")
                        ok = BookmarkEngine.write_tree_to_browser(src_tree, tgt_browser, profile_id=pid, mode=mode)
                        if not ok:
                            raise OSError("无法写入书签，请检查文件是否被占用")
                        self.log(f"✅ {tgt_browser.display_name} ({tgt_prof['name']}) 本地书签同步成功！")
                        success_count += 1
                    except Exception as error:
                        reason = f'{type(error).__name__}: {error}'
                        failures.append((f"{tgt_browser.display_name} ({tgt_prof['name']})", reason))
                        self.log(f"❌ {tgt_browser.display_name} ({tgt_prof['name']}) 同步失败: {reason}", exc_info=True)
                        fail_count += 1
            except Exception as error:
                fatal_error = f'{type(error).__name__}: {error}'
                self.log(f"❌ 同步已停止: {fatal_error}", exc_info=True)

            def finish_ui():
                self.sync_bm_btn.configure(state="normal")
                self.refresh_all_browsers()
                if fatal_error:
                    self.set_status("书签同步已停止", C_TEXT_RED)
                    log_tip = f'\n\n详细日志：{self.log_path}' if self.log_path else ''
                    messagebox.showerror("同步已停止", fatal_error + log_tip)
                elif fail_count == 0:
                    self.set_status("🎉 多账号书签同步全部成功！", C_TEXT_GREEN)
                    tip = f"快照备份已保存为: {snapshot_id}" if snapshot_id else "未创建备份"
                    account_tip = "\n\n请保持目标账号的书签云同步关闭。重新开启后，云端旧书签仍可能被合并回来。" if mode == 'overwrite' and any(b.key != 'firefox' for _, _, b, _ in targets) else ""
                    messagebox.showinfo("同步完成", f"已将 {src_desc} 的书签写入并核对选中的 {success_count} 个目标账号的本地书签。\n请打开目标浏览器查看结果。\n\n{tip}{account_tip}")
                else:
                    self.set_status("书签同步部分失败", C_TEXT_RED)
                    messagebox.showwarning("同步完成（有错误）", format_sync_failure(success_count, failures, self.log_path))
            self.after(0, finish_ui)

        threading.Thread(target=worker, daemon=True).start()

    # ==================== Sessions Logic ====================

    def extract_source_tabs(self):
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        src_browser = self.browsers.get(src_key)
        if not src_browser:
            return

        self.tab_stats_lbl.configure(text="⏳ 正在提取标签页...", text_color=C_TEXT_AMBER)

        def worker():
            tabs = TabsEngine.get_open_tabs(src_browser, profile_id=src_prof_id)
            def update():
                self.extracted_tabs = tabs
                self._render_tabs_list()
            self.after(0, update)
        threading.Thread(target=worker, daemon=True).start()

    def _render_tabs_list(self):
        for w in self.tabs_scroll_frame.winfo_children():
            w.destroy()

        self.tab_checkbox_vars = []

        if not self.extracted_tabs:
            ctk.CTkLabel(
                self.tabs_scroll_frame, 
                text="（未在当前基准源账号中提取到正在打开的标签页）",
                text_color=C_TEXT_MUTED
            ).pack(pady=20)
            self.tab_stats_lbl.configure(text="当前 0 个标签页", text_color=C_TEXT_MUTED)
            return

        src_browser = self.browsers.get(self.source_key_var.get())
        src_name = src_browser.display_name if src_browser else "浏览器"
        self.tab_stats_lbl.configure(
            text=f"从 {src_name} 提取到 {len(self.extracted_tabs)} 个标签页", 
            text_color=C_TEXT_GREEN
        )
        self.log(f"已提取 {src_name} 的 {len(self.extracted_tabs)} 个会话标签页")

        for idx, tab in enumerate(self.extracted_tabs):
            item_frame = ctk.CTkFrame(
                self.tabs_scroll_frame, 
                corner_radius=6, 
                fg_color=C_CARD_BG,
                border_width=1,
                border_color=C_CARD_BORDER
            )
            item_frame.pack(fill="x", padx=5, pady=3)

            cb_var = ctk.BooleanVar(value=tab.selected)
            self.tab_checkbox_vars.append(cb_var)

            def make_handler(t_obj, v_obj):
                return lambda: setattr(t_obj, 'selected', v_obj.get())

            cb = ctk.CTkCheckBox(
                item_frame,
                text="",
                width=24,
                variable=cb_var,
                command=make_handler(tab, cb_var)
            )
            cb.pack(side="left", padx=(10, 5), pady=8)

            ctk.CTkLabel(
                item_frame, 
                text=f"{idx + 1:02d}", 
                width=28,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=C_TEXT_MUTED
            ).pack(side="left", padx=2)

            info_box = ctk.CTkFrame(item_frame, fg_color="transparent")
            info_box.pack(side="left", fill="x", expand=True, padx=5)

            ctk.CTkLabel(
                info_box, 
                text=tab.title, 
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=C_TEXT_MAIN,
                anchor="w"
            ).pack(fill="x")

            ctk.CTkLabel(
                info_box, 
                text=tab.url, 
                font=ctk.CTkFont(size=11),
                text_color=C_TEXT_BLUE,
                anchor="w"
            ).pack(fill="x")

            def make_open_fn(url_to_open):
                return lambda: webbrowser.open(url_to_open)

            ctk.CTkButton(
                item_frame,
                text="🔗 打开",
                width=55,
                height=24,
                font=ctk.CTkFont(size=11),
                fg_color=C_BTN_SEC_BG,
                hover_color=C_BTN_SEC_HOVER,
                text_color=C_BTN_SEC_TEXT,
                command=make_open_fn(tab.url)
            ).pack(side="right", padx=10)

    def set_all_tabs(self, select: bool):
        for v in self.tab_checkbox_vars:
            v.set(select)
        for t in self.extracted_tabs:
            t.selected = select

    def launch_tabs_in_targets(self):
        targets = self.get_selected_target_items()
        selected_tabs = [t for t in self.extracted_tabs if t.selected]

        if not selected_tabs:
            messagebox.showwarning("提示", "请至少勾选一个要打开的标签页！")
            return
        if not targets:
            messagebox.showwarning("提示", "请至少勾选一个目标同步账号！")
            return

        for _, pid, binfo, prof in targets:
            if binfo and binfo.exe_path:
                self.log(f"正在向 {binfo.display_name} ({prof['name']}) 发送打开 {len(selected_tabs)} 个标签指令...")
                TabsEngine.launch_tabs_in_browser(binfo.exe_path, selected_tabs, profile_id=pid)

        messagebox.showinfo("成功", f"已在选中的 {len(targets)} 个目标浏览器账号中发出打开标签指令！")

    def save_tabs_as_bookmarks(self):
        src_key = self.source_key_var.get()
        src_prof_id = self.source_profile_id_var.get()
        src_browser = self.browsers.get(src_key)
        targets = self.get_selected_target_items()
        selected_tabs = [t for t in self.extracted_tabs if t.selected]

        if not selected_tabs:
            messagebox.showwarning("提示", "请至少勾选一个要保存的标签页！")
            return
        if not targets:
            messagebox.showwarning("提示", "请至少勾选一个目标同步账号！")
            return

        src_prof = next((p for p in src_browser.profiles if p['id'] == src_prof_id), None)
        src_desc = f"{src_browser.display_name} ({src_prof['name'] if src_prof else src_prof_id})"
        target_descs = [f"{b.display_name} ({p['name']})" for _, _, b, p in targets]

        if self.enable_backup_var.get():
            self.backup_mgr.create_snapshot(self.browsers, "会话标签存为书签", src_desc, target_descs)

        saved = []
        for _, pid, binfo, prof in targets:
            folder_title = f"📂 同步标签组 [{src_browser.display_name} - {time.strftime('%m-%d %H:%M')}]"
            ok = TabsEngine.save_tabs_as_bookmark_folder(binfo, selected_tabs, profile_id=pid, folder_name=folder_title)
            if ok:
                saved.append(f"{binfo.display_name} ({prof['name']})")
                self.log(f"已将标签组保存至 {binfo.display_name} ► {prof['name']} 书签栏")

        self.refresh_all_browsers()
        messagebox.showinfo("成功", f"已在以下浏览器账号的书签栏中创建了会话标签组：\n{', '.join(saved)}")

    def export_tabs_html(self):
        selected_tabs = [t for t in self.extracted_tabs if t.selected]
        if not selected_tabs:
            messagebox.showwarning("提示", "请至少勾选一个要导出的标签页！")
            return

        src_browser = self.browsers.get(self.source_key_var.get())
        src_name = src_browser.display_name if src_browser else "浏览器"
        
        default_name = f"同步标签页便签_{src_name}_{time.strftime('%Y%m%d_%H%M%S')}.html"
        save_path = filedialog.asksaveasfilename(
            title="保存标签页便签 HTML",
            defaultextension=".html",
            initialfile=default_name,
            filetypes=[("HTML 网页", "*.html")]
        )
        if not save_path:
            return

        TabsEngine.generate_tabs_launchpad_html(selected_tabs, src_name, save_path)
        self.log(f"已导出便签网页: {save_path}")
        if messagebox.askyesno("导出成功", f"已成功导出便签网页到：\n{save_path}\n\n是否立即在默认浏览器中打开预览？"):
            os.startfile(save_path)

    # ==================== Backups UI Logic (Delete Single, Batch, All) ====================

    def refresh_backups_list(self):
        for w in self.backups_scroll_frame.winfo_children():
            w.destroy()

        self.backup_select_vars = {}
        snapshots = self.backup_mgr.list_snapshots()
        if not snapshots:
            ctk.CTkLabel(
                self.backups_scroll_frame, 
                text="（暂无历史备份，执行书签同步时会自动生成快照备份）",
                text_color=C_TEXT_MUTED
            ).pack(pady=25)
            return

        for sp in snapshots:
            sp_id = sp.get('id', '')
            card = ctk.CTkFrame(
                self.backups_scroll_frame, 
                corner_radius=8, 
                fg_color=C_CARD_BG,
                border_width=1,
                border_color=C_CARD_BORDER
            )
            card.pack(fill="x", padx=5, pady=4)

            # Checkbox for batch deletion
            cb_var = ctk.BooleanVar(value=False)
            self.backup_select_vars[sp_id] = cb_var
            ctk.CTkCheckBox(
                card,
                text="",
                width=24,
                variable=cb_var
            ).pack(side="left", padx=(10, 5), pady=10)

            # Left Info
            info_box = ctk.CTkFrame(card, fg_color="transparent")
            info_box.pack(side="left", fill="x", expand=True, padx=6, pady=10)

            title_str = f"🛡️ 快照 {sp_id}  |  操作: {sp.get('action', '')}  |  时间: {sp.get('time_str', '')}"
            ctk.CTkLabel(info_box, text=title_str, font=ctk.CTkFont(size=12, weight="bold"), text_color=C_TEXT_MAIN, anchor="w").pack(fill="x")

            files_dict = sp.get('files', {})
            counts_dict = sp.get('counts', {})
            desc_parts = []
            for item_k, item_info in files_dict.items():
                b_name = item_info.get('browser_key', '').upper()
                p_name = item_info.get('profile_name', '')
                cnt = counts_dict.get(item_k, 0)
                desc_parts.append(f"{b_name}({p_name}): {cnt}项")

            desc_str = f"备份涵盖账号: {', '.join(desc_parts)}"
            ctk.CTkLabel(info_box, text=desc_str, font=ctk.CTkFont(size=11), text_color=C_TEXT_MUTED, anchor="w").pack(fill="x")

            # Right Buttons: Restore + Delete Single
            btn_box = ctk.CTkFrame(card, fg_color="transparent")
            btn_box.pack(side="right", padx=10, pady=10)

            def make_restore_fn(target_id):
                return lambda: self.restore_snapshot(target_id)

            def make_delete_fn(target_id):
                return lambda: self.delete_single_backup(target_id)

            ctk.CTkButton(
                btn_box,
                text="🗑️ 删除",
                width=65,
                height=28,
                fg_color="#ef4444",
                hover_color="#dc2626",
                text_color="#ffffff",
                font=ctk.CTkFont(size=11),
                command=make_delete_fn(sp_id)
            ).pack(side="right", padx=4)

            ctk.CTkButton(
                btn_box,
                text="⏪ 一键还原",
                width=95,
                height=28,
                fg_color="#f59e0b",
                hover_color="#d97706",
                text_color="#ffffff",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=make_restore_fn(sp_id)
            ).pack(side="right", padx=4)

    def restore_snapshot(self, snapshot_id: str):
        confirm = messagebox.askyesno(
            "确认还原", 
            f"确定要还原快照【{snapshot_id}】中的浏览器书签吗？\n\n警告：还原操作将覆盖当前各浏览器账号的书签内容，建议在浏览器关闭时操作。"
        )
        if not confirm:
            return

        ok, msg = self.backup_mgr.restore_snapshot(snapshot_id)
        if ok:
            self.log(f"快照还原成功: {msg}")
            messagebox.showinfo("还原成功", msg)
            self.refresh_all_browsers()
        else:
            self.log(f"快照还原失败: {msg}")
            messagebox.showerror("还原失败", msg)

    def delete_single_backup(self, snapshot_id: str):
        confirm = messagebox.askyesno("确认删除", f"确定要删除快照【{snapshot_id}】吗？删除后将无法通过此快照还原。")
        if not confirm:
            return
        ok, msg = self.backup_mgr.delete_snapshot(snapshot_id)
        if ok:
            self.log(f"已删除快照: {snapshot_id}")
            self.refresh_backups_list()
        else:
            messagebox.showerror("错误", msg)

    def delete_selected_backups(self):
        selected_ids = [sid for sid, var in self.backup_select_vars.items() if var.get()]
        if not selected_ids:
            messagebox.showinfo("提示", "请先在备份列表左侧勾选要删除的快照。")
            return
        confirm = messagebox.askyesno("批量删除", f"确定要删除选中的 {len(selected_ids)} 个备份快照吗？")
        if not confirm:
            return
        success_cnt, fail_cnt = self.backup_mgr.delete_snapshots_batch(selected_ids)
        self.log(f"批量删除快照完成: 成功 {success_cnt} 个，失败 {fail_cnt} 个")
        self.refresh_backups_list()
        messagebox.showinfo("删除完成", f"已成功删除 {success_cnt} 个快照。")

    def delete_all_backups(self):
        snapshots = self.backup_mgr.list_snapshots()
        if not snapshots:
            messagebox.showinfo("提示", "当前没有历史备份。")
            return
        confirm = messagebox.askyesno(
            "⚠️ 危险操作：清空全部备份", 
            f"确定要清空全部 {len(snapshots)} 个历史备份快照吗？\n\n所有历史备份将被彻底删除且无法恢复！",
            icon="warning"
        )
        if not confirm:
            return
        ok, msg = self.backup_mgr.delete_all_snapshots()
        if ok:
            self.log("已清空全部历史快照备份。")
            self.refresh_backups_list()
            messagebox.showinfo("清空完成", msg)
        else:
            messagebox.showerror("清空失败", msg)
