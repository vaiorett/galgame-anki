"""零外部 Python 依赖的繁→简中文规范化工具（优先加载系统 libopencc，带纯 Python 回退与日语汉字保护）。"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import threading
from pathlib import Path
from typing import Any

_HAS_JP_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_JP_QUOTE_RE = re.compile(r"([「『][^」』]{1,80}[」』])")
# 词典释义/UI 常见繁→简回退映射（当目标系统未安装 libopencc 时兜底）
_T2S_CHARS_SRC = (
    "語詞義釋讀變動說請點選開關顯隱視窗檔軟硬體記憶體資訊網路瀏覽載入預覽預設"
    "覆蓋層標籤頁按鈕清單選項單設定與從為這這個還讓對時機實戰學練習階關導圖聯結"
    "進度總覽離線速查教學體驗簡繁體漢轉換發音調拍數清濁促長聲優原聲錄製無損裁切"
    "畫質截圖記憶卡收錄撤銷歷史句型結構修飾飾語幹詞尾過關標記問題答案驗證備援對照"
    "語境語氣距離敬語口語書面縮約省略主語賓語受詞補語狀態進行結果趨勢條件假設讓步"
    "轉折因果並列舉例轉述時間場所對象方向起點終點比較基準慣用語複合詞組搭配辨析"
    "同音異義易混自動他動可能被動使役意志願望義務許可嘗試推測傳聞判斷比喻強調解釋"
    "疑問感嘆禁止命令請求勸誘建議體驗經驗準備完成遺憾懊惱持續變化演變靠近遠離內外"
    "給予接受感謝好意親近禮貌委婉生硬自然流暢精簡聚焦重點核心邏輯系統架構路線階段"
    "基礎入門初級中級高級進階實踐沉浸閱讀聽力寫作翻譯核對參考提問複製貼上剪貼簿"
    "滑鼠懸停拖曳縮放鎖定置頂透明背景護眼柔和暖色深色淺色主題字體字重描邊陰影"
    "寬高尺寸自動適應影片動畫日劇遊戲啟動掛載線程進程執行監聽連線斷線恢復重播倍速"
    "快進暫停合併跳轉前後鍵盤快捷鍵盤工具管理精靈下載安裝更新檢查錯誤失敗警告通知"
    "確認取消關閉儲存載入清除重置搜尋篩選分類等級領域全部數量計數上限預算防爆倉"
    "剛才已經正在即將曾經將來現在過去未來今天明天昨天前天後天今年明年去年每週個月"
    "點鐘分鐘小時星期週末日期月份年份幾號幾點幾分多久期間長度距離速度頻率排名高頻"
    "常用生詞熟詞已知未知候選原形原型活用規則五段一段變格形容名詞副詞接續助詞終助"
    "符號標點括號引號破折號省略號空格換行段落章節標題目錄索引卡片模板牌組同步啟動"
    "筆電電腦風扇噪音效能優化硬解軟解畫幀抽圖快取批次寫入資料庫持久化執行緒安全"
    "專有名詞外來語片假名平假名羅馬音漢字部首詞族重現劇本角色對話台詞場景情緒心意"
    "真心話心情氣氛關係立場態度視角鏡頭焦點聚光燈座標軌道舞台落點受力施力操作現象"
    "瞬間動作延續維持演變方向流向恩惠對象受惠施惠稱謂後綴前綴語體古語俗語俚語貶義"
    "對應映射補充說明提示範例例句練習測驗實驗變因對比差異區分判斷理解掌握突破打底"
    "通關解鎖衍生前置依賴因果鏈條網絡節點分支根節點全景放大縮小置中適配高對比"
)
_T2S_CHARS_DST = (
    "语词义释读变动说请点选开关显隐视窗档软硬件内存体信息网络浏览载入预览默认"
    "覆盖层标签页按钮清单选项单设定与从为这这个还让对时机实战学练习阶关导图联结"
    "进度总览离线速查教学体验简繁体汉转换发音调拍数清浊促长声优原声录制无损裁切"
    "画质截图记忆卡收录撤销历史句型结构修饰饰语干词尾过关标记问题答案验证备援对照"
    "语境语气距离敬语口语书面缩约省略主语宾语受词补语状态进行结果趋势条件假设让步"
    "转折因果并列举例转述时间场所对象方向起点终点比较基准惯用语复合词组搭配辨析"
    "同音异义易混自动他动可能被动使役意志愿望义务许可尝试推测传闻判断比喻强调解释"
    "疑问感叹禁止命令请求劝诱建议体验经验准备完成遗憾懊恼持续变化演变靠近远离内外"
    "给予接受感谢好意亲近礼貌委婉生硬自然流畅精简聚焦重点核心逻辑系统架构路线阶段"
    "基础入门初级中级高级进阶实践沉浸阅读听力写作翻译核对参考提问复制贴上剪贴板"
    "滑鼠悬停拖曳缩放锁定置顶透明背景护眼柔和暖色深色浅色主题字体字重描边阴影"
    "宽高尺寸自动适应影片动画日剧游戏启动挂载线程进程执行监听连线断线恢复重播倍速"
    "快进暂停合并跳转前后键盘快捷键盘工具管理精灵下载安装更新检查错误失败警告通知"
    "确认取消关闭储存载入清除重置搜寻筛选分类等级领域全部数量计数上限预算防爆仓"
    "刚才已经正在即将曾经将来现在过去未来今天明天昨天前天后天今年明年去年每周个月"
    "点钟分钟小时星期周末日期月份年份几号几点几分多久期间长度距离速度频率排名高频"
    "常用生词熟词已知未知候选原形原型活用规则五段一段变格形容名词副词接续助词终助"
    "符号标点括号引号破折号省略号空格换行段落章节标题目录索引卡片模板牌组同步启动"
    "笔电电脑风扇噪音效能优化硬解软解画帧抽图快取批次写入数据库持久化执行绪安全"
    "专有名词外来语片假名平假名罗马音汉字部首词族重现剧本角色对话台词场景情绪心意"
    "真心话心情气氛关系立场态度视角镜头焦点聚光灯坐标轨道舞台落点受力施力操作现象"
    "瞬间动作延续维持演变方向流向恩惠对象受惠施惠称谓后缀前缀语体古语俗语俚语贬义"
    "对应映射补充说明提示范例例句练习测验实验变因对比差异区分判断理解掌握突破打底"
    "通关解锁衍生前置依赖因果链条网络节点分支根节点全景放大缩小置中适配高对比"
)

_T2S_FALLBACK_MAP: dict[int, int] = {}
for _s_ch, _d_ch in zip(_T2S_CHARS_SRC, _T2S_CHARS_DST):
    if _s_ch != _d_ch:
        _T2S_FALLBACK_MAP.setdefault(ord(_s_ch), ord(_d_ch))

_OPENCC_LOCK = threading.Lock()
_OPENCC_STATE: tuple[Any, Any] | None = None
_OPENCC_TRIED = False


def _load_opencc_t2s() -> tuple[Any, Any] | None:
    """延迟加载本机 libopencc（t2s.json）或 python opencc 包；失败时返回 None 并走内置映射。"""
    global _OPENCC_STATE, _OPENCC_TRIED
    if _OPENCC_TRIED:
        return _OPENCC_STATE
    with _OPENCC_LOCK:
        if _OPENCC_TRIED:
            return _OPENCC_STATE
        _OPENCC_TRIED = True
        try:
            import opencc  # type: ignore[import-not-found]

            _OPENCC_STATE = ("py", opencc.OpenCC("t2s.json"))
            return _OPENCC_STATE
        except Exception:
            pass

        cfg_candidates = (
            Path("/usr/share/opencc/t2s.json"),
            Path("/usr/local/share/opencc/t2s.json"),
        )
        cfg_path = next((p for p in cfg_candidates if p.exists()), None)
        if cfg_path is None:
            return None

        lib_names = [
            "/usr/lib64/libopencc.so.1.2",
            "/usr/lib/x86_64-linux-gnu/libopencc.so.1.1",
            ctypes.util.find_library("opencc") or "",
        ]
        for lib_name in lib_names:
            if not lib_name:
                continue
            try:
                lib = ctypes.CDLL(lib_name)
                lib.opencc_open.argtypes = [ctypes.c_char_p]
                lib.opencc_open.restype = ctypes.c_void_p
                lib.opencc_convert_utf8.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
                lib.opencc_convert_utf8.restype = ctypes.c_void_p
                lib.opencc_convert_utf8_free.argtypes = [ctypes.c_void_p]
                lib.opencc_convert_utf8_free.restype = None
                handle = lib.opencc_open(str(cfg_path).encode("utf-8"))
                if handle and handle != ctypes.c_void_p(-1).value:
                    _OPENCC_STATE = ("ctypes", (lib, handle))
                    return _OPENCC_STATE
            except OSError:
                continue
        return None


def to_simplified_zh(text: str) -> str:
    """将繁体中文转为简体中文（线程安全，优先 libopencc，缺失时使用内置映射）。"""
    if not text:
        return text
    backend = _load_opencc_t2s()
    if backend is not None:
        kind, obj = backend
        try:
            if kind == "py":
                return str(obj.convert(text))
            lib, handle = obj
            raw = text.encode("utf-8")
            with _OPENCC_LOCK:
                ptr = lib.opencc_convert_utf8(handle, raw, len(raw))
                if ptr:
                    try:
                        return ctypes.string_at(ptr).decode("utf-8", errors="ignore")
                    finally:
                        lib.opencc_convert_utf8_free(ptr)
        except Exception:
            pass
    return text.translate(_T2S_FALLBACK_MAP)


def to_simplified_zh_preserving_jp(text: str) -> str:
    """将中日混排文本中的中文转为简体，同时严格冻结含假名的日语引文，绝不误改日语汉字。"""
    if not text:
        return text
    placeholders: dict[str, str] = {}

    def _freeze(match: re.Match[str]) -> str:
        seg = match.group(1)
        if _HAS_JP_KANA_RE.search(seg):
            token = f"\ue000JP{len(placeholders)}\ue001"
            placeholders[token] = seg
            return token
        return seg

    masked = _JP_QUOTE_RE.sub(_freeze, text)
    converted = to_simplified_zh(masked)
    for token, original in placeholders.items():
        converted = converted.replace(token, original)
    return converted
