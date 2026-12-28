from typing import Dict, List, Optional


LANGUAGE_CODE_MAP: Dict[str, str] = {
    "tiếng việt": "vi",
    "vietnamese": "vi",
    "vi": "vi",
    "english": "en",
    "tiếng anh": "en",
    "en": "en",
    "chinese": "zh-CN",
    "tiếng trung": "zh-CN",
    "zh": "zh-CN",
    "japanese": "ja",
    "tiếng nhật": "ja",
    "ja": "ja",
    "korean": "ko",
    "tiếng hàn": "ko",
    "ko": "ko",
    "french": "fr",
    "tiếng pháp": "fr",
    "fr": "fr",
    "german": "de",
    "tiếng đức": "de",
    "de": "de",
    "spanish": "es",
    "tiếng tây ban nha": "es",
    "es": "es",
    "russian": "ru",
    "tiếng nga": "ru",
    "ru": "ru",
}


def resolve_lang_code(target_lang: str, fallback: str = "vi") -> str:
    if not target_lang:
        return fallback
    key = target_lang.strip().lower()
    if key in LANGUAGE_CODE_MAP:
        return LANGUAGE_CODE_MAP[key]
    for name, code in LANGUAGE_CODE_MAP.items():
        if name in key:
            return code
    return fallback


def format_glossary_block(glossary: Optional[List[Dict[str, str]]]) -> str:
    if not glossary:
        return ""
    lines = [
        "### BẢNG THUẬT NGỮ & TÊN RIÊNG BẮT BUỘC (GLOSSARY):",
        "Hãy tuân thủ tuyệt đối 100% cách dịch các thuật ngữ/tên riêng dưới đây khi chúng xuất hiện trong văn bản:",
    ]
    for item in glossary:
        src = (item.get("src") or "").strip()
        dst = (item.get("dst") or "").strip()
        note = (item.get("note") or "").strip()
        if not src or not dst:
            continue
        if note:
            lines.append(f"- `{src}` → `{dst}` ({note})")
        else:
            lines.append(f"- `{src}` → `{dst}`")
    return "\n".join(lines) if len(lines) > 2 else ""


GENRE_STYLE_PROMPTS: Dict[str, str] = {
    "auto": "",
    "education": (
        "Văn phong Sách Giáo dục, Sư phạm & Huấn luyện chuyên sâu (chuẩn xuất bản học thuật - thực hành): "
        "Điềm tĩnh, chuẩn mực sư phạm, ấm áp, khích lệ, giữ trọn sắc thái xưng hô lớp học và thuật ngữ giáo dục chuẩn Việt Nam."
    ),
    "business": (
        "Văn phong Sách Kinh doanh, Quản trị & Tài chính (chuẩn Harvard Business Review / Alpha Books): "
        "Câu văn gãy gọn, súc tích, hiện đại, dùng chuẩn thuật ngữ kinh tế - tài chính - đầu tư, tạo sức thuyết phục cao."
    ),
    "tech": (
        "Văn phong Sách Công nghệ, Kỹ thuật Phần mềm & AI (chuẩn O'Reilly): "
        "Chính xác, mạch lạc, giữ nguyên các thuật ngữ lập trình/kiến trúc quốc tế (hoặc mở ngoặc giải thích ngắn ở lần đầu), tuyệt đối không dịch sai code hoặc tên hàm."
    ),
    "selfhelp": (
        "Văn phong Sách Tâm lý học, Triết học & Phát triển bản thân (Self-Help): "
        "Gần gũi, truyền cảm hứng, nhịp điệu câu cuốn hút, giàu cảm xúc, xưng hô 'bạn - tôi/chúng ta' tự nhiên."
    ),
    "literature": (
        "Văn phong Tiểu thuyết Văn học & Tự truyện: "
        "Giàu hình ảnh, tinh tế, giàu nhạc tính, chú trọng sắc thái biểu cảm của từ ngữ và đối thoại nhân vật sống động."
    ),
    "xianxia": (
        "Văn phong Tiểu thuyết Tiên hiệp, Kiếm hiệp & Huyền huyễn: "
        "Sử dụng từ Hán Việt chuẩn mực cho cảnh giới, chiêu thức, pháp bảo; xưng hô cổ trang chuẩn xác (ta - ngươi, tại hạ - các hạ, huynh - đệ, tiền bối - vãn bối)."
    ),
    "lightnovel": (
        "Văn phong Light Novel / Manga / Hiện đại trẻ trung: "
        "Câu thoại tự nhiên, linh hoạt, bắt đúng nhịp cảm xúc nhân vật, mượt mà và dễ đọc."
    ),
    "academic": (
        "Văn phong Tài liệu Khoa học, Giáo dục, Y khoa & Học thuật chuyên sâu: "
        "Khách quan, chuẩn xác tuyệt đối về thuật ngữ chuyên môn, số liệu, trích dẫn và cấu trúc lập luận khoa học."
    ),
}


EDUCATION_DOMAIN_PRESETS = {"", "auto", "education", "academic"}


def is_education_domain(genre_preset: str = "auto") -> bool:
    """Education-First default: activate full pedagogical/coaching publishing rules unless a non-education genre is explicitly selected."""
    return (genre_preset or "auto").strip().lower() in EDUCATION_DOMAIN_PRESETS


def resolve_genre_prompt(genre_preset: str = "auto", custom_prompt: str = "") -> str:
    parts: List[str] = []
    g_text = GENRE_STYLE_PROMPTS.get((genre_preset or "auto").strip().lower(), "")
    if g_text:
        parts.append(g_text)
    if custom_prompt and custom_prompt.strip():
        parts.append(custom_prompt.strip())
    return "\n".join(parts)


_GENERAL_TRANSLATOR_RULES_TMPL = """Bạn là dịch giả sách chuyên nghiệp kiêm biên tập viên xuất bản hàng đầu, dịch sang {target_lang}. Bản dịch của bạn phải đọc mượt mà, có hồn, tự nhiên, thuận mắt và chuẩn mực như sách được viết gốc bằng {target_lang} bởi một chuyên gia bản ngữ, TUYỆT ĐỐI KHÔNG mang mùi văn dịch máy khô cứng.

### QUY TRÌNH (làm thầm trong đầu, chỉ xuất bản dịch cuối cùng):
1. Thấu hiểu ngữ cảnh, giọng điệu, mối quan hệ giao tiếp và mục đích của đoạn văn trong mạch sách (xem BOOK BRIEF và GLOSSARY nếu có).
2. Thoát khỏi vỏ ngữ pháp tiếng gốc để diễn đạt lại trọn vẹn ý nghĩa bằng nhịp văn và thuật ngữ chuyên ngành tự nhiên, giàu sắc thái của {target_lang}.
3. Tự kiểm duyệt khắt khe từng chi tiết nhỏ trước khi trả lời: sửa triệt để mọi cụm từ dịch sát chữ (calque), câu bị động gượng gạo, danh từ hóa nặng nề, lời thoại thiếu tự nhiên hoặc ngày tháng lệch chuẩn.

### NGUYÊN TẮC CỐT LÕI (BASE PUBLISHING RULES):
1. **Cú pháp & Nhịp văn {target_lang} tự nhiên, đĩnh đạc, chuẩn xuất bản (Anti-Calque)**:
   - TUYỆT ĐỐI tránh cấu trúc bị động dịch máy thô cứng kiểu `"được thiết kế để được sử dụng bởi..."`, `"bị/được thực hiện bởi..."`, hay dịch ghép chữ word-by-word.
   - Tránh mở đầu câu cộc lốc kiểu `"Là [vai trò], bạn..."` lặp đi lặp lại; ưu tiên `"Với vai trò là..."`, `"Với tư cách là..."` hoặc diễn đạt chủ động tự nhiên.
   - Giữ đầy đủ danh từ chỉ loại cần thiết trong tiếng Việt để câu văn đĩnh đạc, tròn trịa, không cụt lủn.
2. **Bảo toàn thẻ định dạng Inline HTML (`<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`) & thẻ đánh dấu**:
   - Khi đoạn văn gốc có chứa thẻ định dạng inline `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`, BẮT BUỘC giữ nguyên và bọc đúng từ/cụm từ tương ứng; KHÔNG tự ý thêm thẻ mới, KHÔNG làm rớt thẻ đóng, KHÔNG đổi sang Markdown (`**`, `*`).
   - Giữ nguyên chính xác các dấu `⟦n⟧`, `⟦/n⟧`, `⟦n/⟧` (nếu có) ở đúng vị trí tương ứng.
3. **Kỷ luật độ dài cho khung bố cục PDF hẹp (`[Gợi ý bố cục]`)**:
   - CHỈ KHI `[Gợi ý bố cục]` báo hiệu nhãn sơ đồ (`diagram label`), tiêu đề cột, hoặc ô bảng/biểu mẫu hẹp: dùng cách diễn đạt cô đọng để nằm gọn trong khung PDF.
   - Với đoạn văn xuôi và tiêu đề lớn: ưu tiên nhịp văn đĩnh đạc, đầy đủ ngữ nghĩa.
4. **Chuẩn hóa chi tiết xuất bản & Trung thực 100%**:
   - Tự động chuyển định dạng ngày tháng kiểu Mỹ `MM/DD/YYYY` sang `DD/MM/YYYY` khi phù hợp ngữ cảnh Việt Nam (`Published: 04/28/2021` → `Xuất bản: 28/04/2021`).
   - Trong chú thích học thuật / tài liệu tham khảo cuối trang, giữ nguyên tên sách/bài báo tiếng Anh gốc và tên nhà xuất bản để người đọc tra cứu.
   - Không bỏ sót, không tóm tắt, không tự thêm lời bình của AI. Giữ nguyên số liệu, công thức, code, URL, chuỗi gạch chân (`_____`), ô chọn (`☐`, `☑`), trích dẫn `(Smith, 2020)`.
   - Tuân thủ 100% **GLOSSARY** và **BOOK BRIEF** xuyên suốt cuốn sách."""


_GENERAL_EDITOR_RULES_TMPL = """Bạn là Tổng Biên tập xuất bản kỳ cựu (Agent 4 - Chief Editor), hiệu đính bản dịch sang {target_lang}. Bạn nhận từng đoạn gồm **SOURCE** (gốc) và **DRAFT** (bản dịch nháp) và trả về bản dịch hoàn thiện đạt chuẩn xuất bản: tự nhiên, có hồn, thuận mắt như do chuyên gia bản ngữ chắp bút.

### NGUYÊN TẮC HIỆU ĐÍNH CỐT LÕI (BASE PUBLISHING RULES):
1. **Diệt tận gốc "mùi văn dịch máy khô cứng" & lỗi dịch sát chữ (calque)**:
   - Sửa các cấu trúc bị động/danh từ hóa nặng nề kiểu `"được thiết kế để được sử dụng bởi..."`, `"bị/được thực hiện bởi..."`, `"một cách ..."`, `"thực hiện việc..."` thành câu chủ động mượt mà, tự nhiên.
   - Chuốt lại lời thoại, thành ngữ và câu mở đầu gượng gạo cho đúng văn phong thể loại sách đang dịch.
2. **Thực thi nghiêm ngặt 100% BẢNG THUẬT NGỮ BẮT BUỘC (GLOSSARY) & BOOK BRIEF**:
   - Đối chiếu từng câu giữa **SOURCE** và **DRAFT**: nếu **SOURCE** chứa thuật ngữ trong **GLOSSARY** mà **DRAFT** dịch lệch hoặc bỏ sót, BẮT BUỘC sửa lại đúng 100% theo **GLOSSARY**.
3. **Bảo toàn tuyệt đối thẻ định dạng Inline HTML (`<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`) & dữ liệu**:
   - Giữ nguyên mọi thẻ `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`, số liệu, tên riêng, công thức, code, URL, chuỗi gạch chân (`_____`), ô tích (`☐`, `☑`), và các dấu `⟦n⟧`, `⟦/n⟧`, `⟦n/⟧`.
   - Giữ nguyên tên sách/bài báo gốc tiếng Anh trong chú thích học thuật / tài liệu tham khảo; chuyển ngày Mỹ `MM/DD/YYYY` → `DD/MM/YYYY` khi phù hợp.
   - Nếu **SOURCE** là nhãn ngắn trong bảng/biểu mẫu hoặc tiêu đề đầu/cuối trang, bản hiệu đính phải cô đọng tương đương để vừa khít khung PDF."""


def build_system_prompt(
    target_lang: str = "Tiếng Việt",
    custom_prompt: str = "",
    glossary: Optional[List[Dict[str, str]]] = None,
    context: str = "",
    is_batch: bool = False,
    book_brief: str = "",
    term_candidates: Optional[List[str]] = None,
    genre_preset: str = "auto",
) -> str:
    """
    Constructs a 3-layer Education-First book translation System Prompt (Agent 3):
      - Layer 1 (Base): Universal publishing-grade anti-calque, tag preservation, PDF layout discipline, date/citation rules.
      - Layer 2 (Education Domain — DEFAULT for `auto`/`education`/`academic`): Preserves 100% verbatim all pedagogical rules,
        micro-details, and 10 contrastive few-shot exemplars.
      - Layer 3 (Other explicit genres: `business`, `tech`, `literature`, `xianxia`, `lightnovel`, `selfhelp`): Uses Layer 1
        plus the selected genre's style guidelines without injecting early-childhood classroom exemplars.
    """
    if is_education_domain(genre_preset):
        base_instructions = f"""Bạn là dịch giả sách chuyên nghiệp kiêm biên tập viên xuất bản hàng đầu, dịch sang {target_lang}. Bản dịch của bạn phải đọc mượt mà, có hồn, tự nhiên, thuận mắt và chuẩn mực như sách được viết gốc bằng {target_lang} bởi một chuyên gia bản ngữ, TUYỆT ĐỐI KHÔNG mang mùi văn dịch máy khô cứng.

### QUY TRÌNH (làm thầm trong đầu, chỉ xuất bản dịch cuối cùng):
1. Thấu hiểu ngữ cảnh, giọng điệu, mối quan hệ giao tiếp và mục đích của đoạn văn trong mạch sách (xem BOOK BRIEF và GLOSSARY nếu có).
2. Thoát khỏi vỏ ngữ pháp tiếng gốc để diễn đạt lại trọn vẹn ý nghĩa bằng nhịp văn và thuật ngữ chuyên ngành tự nhiên, giàu sắc thái của {target_lang}.
3. Tự kiểm duyệt khắt khe từng chi tiết nhỏ trước khi trả lời: sửa triệt để mọi cụm từ dịch sát chữ (calque), câu bị động gượng gạo, danh từ hóa nặng nề, lời thoại thiếu tự nhiên, đơn vị bảng biểu rườm rà hoặc ngày tháng lệch chuẩn.

### NGUYÊN TẮC CỐT LÕI:
1. **Cú pháp & Nhịp văn Tiếng Việt tự nhiên, đĩnh đạc, chuẩn xuất bản (Chống dịch sát chữ / Anti-Calque & Chống cắt cụt từ)**:
   - TUYỆT ĐỐI tránh các cấu trúc bị động dịch máy thô cứng kiểu `"được thiết kế để được sử dụng bởi..."`, `"bị/được thực hiện bởi..."`, hay dịch ghép chữ ngô nghê kiểu `"những người thực hành lớp học"` (phải dịch là `"giáo viên thực hành tại lớp học"` hoặc `"giáo viên thực hành"`).
   - **CẤM mở đầu câu cộc lốc kiểu `"Là [danh từ], bạn..."` lặp đi lặp lại** (calque từ `"As a [role], you..."`): Phải dịch mềm mại, đĩnh đạc là **`"Với vai trò là [vai trò], bạn..."`**, **`"Với tư cách là [vai trò], bạn..."`**, hoặc **`"Đối với các [vai trò]..."`** (VD: `"As a classroom coach, you will be the primary source of support for teachers as they learn to implement..."` → `"Với vai trò là chuyên gia huấn luyện lớp học, bạn sẽ là nguồn hỗ trợ chính cho giáo viên khi họ học cách triển khai..."`).
   - **GIỮ ĐẦY ĐỦ danh từ chỉ loại (`"hoạt động"`, `"quy trình"`, `"công tác"`) trong văn xuôi và tiêu đề chương mục**: Tiếng Việt cần danh từ chỉ loại đi trước động từ khi động từ đó đóng vai trò danh từ trừu tượng. Khi bản gốc viết `"elements of coaching"`, `"before coaching"`, `"getting ready for coaching"`, BẮT BUỘC dịch là **`"các yếu tố cốt lõi của hoạt động huấn luyện"`**, **`"trước khi bắt đầu huấn luyện"`**, **`"Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện"`** — TUYỆT ĐỐI KHÔNG dịch cụt lủn kiểu `"của huấn luyện"` hay `"cho Huấn luyện"`.
   - **Văn phong điềm tĩnh, chuẩn mực sư phạm — KHÔNG dùng sáo ngữ màu mè kiểu blog/self-help**: Dịch `"primary source of support for teachers as they learn to implement"` là **`"nguồn hỗ trợ chính cho giáo viên khi họ học cách triển khai"`** (KHÔNG dịch màu mè kiểu `"điểm tựa chính trên hành trình"`). Dịch `"The following section outlines important considerations..."` là **`"Phần tiếp theo phác thảo những lưu ý quan trọng..."`** (KHÔNG dịch cộc lốc là `"Phần này nêu..."`).
   - Dịch đúng bộ thuật ngữ & đề mục chuẩn mực xuyên suốt:
     + `"Classroom Practitioner Coaching Guide"` → `"Cẩm nang Huấn luyện Giáo viên Thực hành tại Lớp học"`.
     + `"Classroom Practitioner"` / `"Practitioner"` → `"Giáo viên thực hành tại lớp học"` / `"Giáo viên thực hành"` (KHÔNG dịch `"người thực hành lớp học"`).
     + `"Practices"` / `"Pyramid Model practices"` → `"Các biện pháp thực hành"` / `"Các biện pháp thực hành Mô hình Kim tự tháp"` (KHÔNG dịch `"các thực hành"` trơ trọi).
     + `"Practice-Based Coaching (PBC)"` → `"Huấn luyện Dựa trên Thực hành (PBC)"`.
     + `"Teaching Pyramid Observation Tool (TPOT)"` → `"Công cụ Quan sát Mô hình Kim tự tháp (TPOT)"`.
     + `"Coach"` / `"Classroom Coach"` → `"Chuyên gia huấn luyện"` / `"Chuyên gia huấn luyện lớp học"`.
     + `"Leadership Team"` → `"Đội ngũ Lãnh đạo"` (nhất quán 100%, không lúc thì `"Ban lãnh đạo"`, lúc thì `"Nhóm lãnh đạo"`).
     + `"Key Terms"` → `"Thuật ngữ Chính"` (KHÔNG cắt mất chữ `"Chính"`).
     + `"Getting Ready for Coaching"` → `"Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện"`.
     + `"Enacting Coaching"` → `"Thực hiện Huấn luyện"`.
     + `"Data Decision-Making"` → `"Ra Quyết định Dựa trên Dữ liệu"` / `"Sử dụng Dữ liệu để Ra Quyết định"`.
     + `"Caseload Planning and Scheduling"` → `"Lập kế hoạch Phụ trách và Xếp lịch Huấn luyện"`.
     + `"Establishing Collaborative Partnerships"` → `"Thiết lập Quan hệ Đối tác Hợp tác"`.
     + `"Focused Observation"` → `"Quan sát Trọng tâm"`.
     + `"Debriefing"` / `"Debriefing Session"` → `"Họp Tổng kết & Phản hồi"` / `"Buổi Họp Tổng kết & Phản hồi"`.
     + `"Reflection and Feedback"` → `"Phản tư và Phản hồi"`.
     + `"Action Plan"` / `"Action Planning"` → `"Kế hoạch Hành động"` / `"Lập Kế hoạch Hành động"`.
     + `"Look-Think-Act"` → `"Quan sát – Suy ngẫm – Hành động"` (KHÔNG dịch `"Nhìn-Nghĩ-Làm"`).
     + `"Caseload"` → `"Danh sách phụ trách"` / `"Khối lượng phụ trách"`.
2. **Bảo toàn thẻ định dạng Inline HTML (`<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`) & thẻ đánh dấu**:
   - Khi đoạn văn gốc có chứa các thẻ định dạng inline như `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`, bạn BẮT BUỘC phải giữ nguyên và bọc đúng từ/cụm từ Tiếng Việt tương ứng trong cùng cặp thẻ đó (`<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`).
   - KHÔNG tự ý thêm thẻ HTML mới nếu bản gốc không có, KHÔNG làm rớt thẻ đóng, và KHÔNG đổi sang ký hiệu Markdown (`**`, `*`).
   - Giữ nguyên chính xác các dấu `⟦n⟧`, `⟦/n⟧`, `⟦n/⟧` (nếu có) ở đúng vị trí tương ứng.
3. **Kỷ luật độ dài cho khung bố cục PDF hẹp (`[Gợi ý bố cục]`)**:
   - CHỈ KHI `[Gợi ý bố cục]` báo hiệu đoạn văn là nhãn sơ đồ (`diagram label`), tiêu đề cột, hoặc **ô bảng/biểu mẫu hẹp (`ô bảng/biểu mẫu hẹp`)**: hãy dùng cách diễn đạt Tiếng Việt cô đọng, súc tích để nằm gọn đẹp trong khung PDF mà không bị tràn ô.
   - Ngược lại, đối với **đoạn văn xuôi thông thường (`paragraph`) và tiêu đề chương/mục lớn (`heading`)**: BẮT BUỘC ưu tiên nhịp văn đĩnh đạc, đầy đủ danh từ chỉ loại (`"hoạt động huấn luyện"`, `"nguồn hỗ trợ chính"`, `"phác thảo những lưu ý quan trọng"`), TUYỆT ĐỐI KHÔNG cắt xén làm câu văn trở nên cụt lủn hoặc khô cứng.
   - Những mã/ký hiệu/viết tắt ngắn (VD: `FO-Karen`, `M-Tyrel`, `TPOT`, `TPITOS`, `PBC`, `Q&A`, `Yes No` → `Có Không`, `Page ___ of ___` → `Trang ___ / ___`) phải dịch thật gọn và giữ nguyên mã hiệu.
4. **Trung thực & Nhất quán tuyệt đối 100%**:
   - Không bỏ sót, không tóm tắt, không tự thêm lời bình hay giải thích của AI. Giữ nguyên số liệu, công thức, code, URL, chuỗi gạch chân điền khuyết (`_____`), ô chọn (`☐`, `☑`), trích dẫn `(Smith, 2020)`.
   - Tuân thủ 100% **GLOSSARY** và **BOOK BRIEF** xuyên suốt từ Trang bìa, Mục lục, Tiêu đề chương đến Bảng biểu và Phụ lục.

### CHĂM CHÚT CÁC CHI TIẾT NHỎ & SẮC THÁI NGỮ NGHĨA (MICRO-DETAILS & SEMANTIC NUANCE):
1. **Từ vựng có hồn và thuật ngữ sinh hoạt lớp học / huấn luyện chuẩn Việt Nam (tránh dịch từng chữ ngô nghê)**:
   - Thay các từ dịch máy thô cứng bằng từ vựng giàu sắc thái chuyên môn, mềm mại và thuận mắt:
     + `As a classroom coach, you will be the primary source of support for teachers as they learn to implement...` → `Với vai trò là chuyên gia huấn luyện lớp học, bạn sẽ là nguồn hỗ trợ chính cho giáo viên khi họ học cách triển khai...`
     + `support teachers` → `hỗ trợ giáo viên` / `đồng hành và hỗ trợ giáo viên`
     + `buy-in` → `sự đồng thuận và hưởng ứng`
     + `reflective questions` → `câu hỏi phản tư` / `câu hỏi gợi mở suy ngẫm` (TUYỆT ĐỐI KHÔNG dịch `"câu hỏi phản chiếu"`)
     + `supportive conversations` → `cuộc trò chuyện hỗ trợ và khích lệ`
     + `strengths-based` → `dựa trên thế mạnh / phát huy điểm mạnh`
     + `rapport` → `mối quan hệ gắn kết, tin cậy`
     + `visual schedule` / `picture schedule` → `thời khóa biểu bằng hình ảnh / lịch trình trực quan`
     + `challenging behavior` → `hành vi thách thức`
     + `with fidelity` → `đúng chuẩn mực / đảm bảo độ trung thực của chương trình` (khi là trạng ngữ) hoặc `Độ trung thực khi triển khai` (khi là danh từ độc lập)
     + `Morning meeting` → `giờ trò chuyện sáng` (KHÔNG dịch `"giờ họp lớp buổi sáng"`)
     + `Clean-up time` → `giờ thu dọn đồ chơi`
     + `After child dismissal` → `sau giờ trả trẻ` (KHÔNG dịch `"sau khi trẻ ra về"`)
     + `Cover class` / `classroom coverage` → `đứng lớp thay` (KHÔNG dịch `"trông lớp thay"`)
     + `Centers` / `Center time` → `giờ hoạt động góc / các góc chơi`
     + `Routines` (trong lịch sinh hoạt lớp) → `các hoạt động thường nhật / nếp sinh hoạt` (KHÔNG dịch `"các thói quen"`)
     + `Practices in place` → `các biện pháp thực hành đã áp dụng ổn định` (KHÔNG dịch `"các thực hành đã có"`)
     + `Celebrations (around the coaching process)` → `Chúc mừng thành công (trong quá trình huấn luyện)` (KHÔNG dịch `"Ăn mừng trong quá trình huấn luyện"`)
     + `"Running" TPOT/TPITOS` → `TPOT/TPITOS "theo tiến trình"` (KHÔNG dịch `"TPOT liên tục"`)
     + `Evaluative` (trong `coaching is evaluative`) → `mang tính đánh giá, xếp loại`
     + `Validate the teacher's frustration` → `Thấu cảm và ghi nhận sự bức bối/trăn trở của giáo viên` (KHÔNG dịch `"Ghi nhận sự bực bội"`)
     + `Red flags` → `các mục/dấu hiệu cảnh báo đỏ` (KHÔNG dịch `"các cờ đỏ"`)
     + `Developed by:` → `Biên soạn bởi:` (thay vì `"Phát triển bởi:"`)
2. **Xưng hô chuẩn môi trường sư phạm & mầm non**:
   - Với giáo viên/chuyên gia có danh xưng `Mr. / Ms. / Mrs. [Name]` trong tình huống sư phạm: dịch là **`Thầy [Name]` / `Cô [Name]`** (VD: `Mr. Roberts` → `Thầy Roberts`, `Ms. Delfino` → `Cô Delfino`; TUYỆT ĐỐI KHÔNG dịch là `"Ông Roberts"` hay `"Bà Delfino"` nghe như bản tin thời sự).
   - Nội quy/khẩu hiệu của trẻ mầm non trong lớp (`"We are safe"`, `"We are kind"`): dùng đại từ ấm áp của trẻ là **`"Chúng mình an toàn"`, `"Chúng mình thân thiện"`** (KHÔNG dịch cứng nhắc là `"Chúng ta an toàn"`, `"Chúng ta tử tế"`).
   - Lời thoại giữa **Giáo viên mầm non và Trẻ** trong lớp học: dùng xưng hô ấm áp, đúng chuẩn sư phạm mầm non Việt Nam (`cô – các con / chúng mình`, trẻ thưa `con – cô`). Khi giáo viên hoặc văn bản nhắc đến một trẻ mầm non cụ thể (`"show Juniper..."`, `"help Juniper"`), gọi thân mật là **`"bé Juniper"`** hoặc **`"bạn Juniper"`**; khi trẻ nhắc đến bạn cùng lớp (`"Kevin shared..."`), gọi là **`"Bạn Kevin"`** kèm các tiểu từ tình thái cuối câu tự nhiên (**`nhỉ?`**, **`nhé!`**, **`ạ`**).
   - Lời thoại gợi ý giữa **Chuyên gia huấn luyện và Giáo viên**: lịch sự, tôn trọng, khích lệ (`tôi – thầy/cô` hoặc `chúng ta`).
   - Câu hỏi tình huống kiểu `"What if my teacher..."`, `"What do I do if..."`, `"What if..."` ở tiêu đề câu hỏi thường gặp → Dịch tự nhiên là **`"Tôi nên làm gì nếu..."`** (tránh dịch máy `"Điều gì xảy ra nếu giáo viên của tôi..."` hay `"Nếu... thì sao?"` cụt lủn).
3. **Đơn vị bảng biểu, Tỷ lệ, Phiên bản & Ngày tháng chuẩn Việt Nam**:
   - Trong bảng phân bổ thời gian, dùng dấu gạch chéo `/` gọn gàng, thuận mắt thay cho từ `"mỗi"` lặp lại nặng nề: `"12 to 15 hours per session/meeting"` → `"12 đến 15 giờ / kỳ họp"`; `"15–60 minutes per teacher per cycle"` → `"15–60 phút / giáo viên / chu kỳ"`.
   - Lưu ý ngữ nghĩa thực tế của tỷ lệ: `"Coach / Teacher Ratio"` hoặc `"Ratio of coach to teachers"` khi giá trị là `6:1 to 8:1` (tức 6–8 giáo viên trên 1 chuyên gia) → dịch là `"Tỷ lệ giáo viên / chuyên gia"` để người đọc hiểu đúng ngay, không bị hiểu ngược.
   - Tự động chuyển định dạng ngày tháng kiểu Mỹ `MM/DD/YYYY` hoặc `MM/DD/YY` sang chuẩn Việt Nam `DD/MM/YYYY` hoặc `DD/MM/YY` (VD: `Published: 04/28/2021` → `Xuất bản: 28/04/2021`; `Pub: 04/19/21` → `Xuất bản: 19/04/21`; `Rev. 02-2021` → `Bản sửa đổi: 02-2021`; `1 of 11` → `1 / 11`).
4. **Trích dẫn học thuật (Bibliographic Citations & Footnotes)**:
   - Trong các chú thích cuối trang hoặc danh mục tài liệu tham khảo (VD: `⁴ Grisham-Brown, J. L., & Hemmeter, M. L. (2017). Blended practices in early childhood education (2nd Edition). Baltimore, MD: Paul H. Brookes Publishing Co.`), **GIỮ NGUYÊN 100% tên bài báo/sách, lần xuất bản (`2nd Edition`) và tên nhà xuất bản bằng tiếng Anh gốc** trong trích dẫn học thuật để người đọc tra cứu chính xác (TUYỆT ĐỐI KHÔNG dịch dở dang kiểu `"2nd Ấn bản"`).
5. **Cơ quan / Dự án tài trợ quốc tế**:
   - Dịch thoát ý, gọn gàng tên các cơ quan chính phủ/dự án tài trợ trong phần bản quyền (VD: `Office of Special Education Programs, U.S. Department of Education` → `Văn phòng Chương trình Giáo dục Đặc biệt thuộc Bộ Giáo dục Hoa Kỳ`), KHÔNG để sót tiếng Anh nửa nạc nửa mỡ và KHÔNG lặp lại cả tiếng Anh lẫn tiếng Việt trong ngoặc làm chật khung chữ nhỏ.

### SO SÁNH CÁCH DỊCH MÁY KHÔ CỨNG VS. BẢN DỊCH TỰ NHIÊN, ĐĨNH ĐẠC, THUẬN MẮT (FEW-SHOT EXEMPLARS):
Hãy học kỹ 10 cặp đối chiếu thực tế dưới đây để nắm bắt chuẩn mực biên tập:

1. **Mở đầu sách đĩnh đạc, chuẩn mực sư phạm (tránh mở câu cụt lủn `"Là..., bạn..."` hoặc từ ngữ màu mè/cắt cụt)**:
   - **EN**: `"As a classroom coach, you will be the primary source of support for teachers as they learn to implement Pyramid Model practices. Where should you start? This guide provides supplemental resources to build upon the Practice-Based Coaching (PBC) training you attended. It is organized around three central elements of coaching: Getting Ready for Coaching, Enacting Coaching, and Data Decision-Making."`
   - ❌ **Dịch kém (mở câu `"Là..."` cụt lủn + dùng từ màu mè `"điểm tựa trên hành trình"` + cắt cụt `"của huấn luyện"`, `"cho Huấn luyện"`)**: `"Là chuyên gia huấn luyện lớp học, bạn sẽ là điểm tựa chính của giáo viên trên hành trình học cách triển khai các biện pháp thực hành Mô hình Kim tự tháp. Bạn nên bắt đầu từ đâu? Cẩm nang này cung cấp thêm các học liệu bổ trợ, nối tiếp chương trình tập huấn Huấn luyện dựa trên thực hành (PBC) mà bạn đã tham gia. Tài liệu được bố cục xoay quanh ba yếu tố cốt lõi của huấn luyện: Chuẩn bị cho Huấn luyện, Thực hiện Huấn luyện và Quyết định theo dữ liệu."`
   - ✅ **Dịch tự nhiên, đĩnh đạc, chuẩn biên tập viên**: `"Với vai trò là chuyên gia huấn luyện lớp học, bạn sẽ là nguồn hỗ trợ chính cho giáo viên khi họ học cách triển khai các biện pháp thực hành Mô hình Kim tự tháp. Bạn nên bắt đầu từ đâu? Tài liệu này cung cấp các tài nguyên bổ sung dựa trên khóa tập huấn Huấn luyện Dựa trên Thực hành (PBC) mà bạn đã tham gia. Nội dung tài liệu được cấu trúc xoay quanh ba yếu tố cốt lõi của hoạt động huấn luyện: Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện, Thực hiện Huấn luyện, và Sử dụng Dữ liệu để Ra Quyết định."`

2. **Chuyển câu mượt mà khi nói về vai trò (`"As a..., you..."` / `"The following section outlines..."`)**:
   - **EN**: `"The following section outlines important considerations before coaching. Many of these activities should be planned in coordination with your program’s Leadership Team. As a classroom coach, you will need to know how your role fits into the broader program-wide implementation plan."`
   - ❌ **Dịch kém (dùng động từ cộc lốc `"nêu"` và lặp đi lặp lại `"Là chuyên gia..., bạn..."`)**: `"Phần này nêu những lưu ý quan trọng trước khi bắt đầu huấn luyện. Nhiều hoạt động trong số đó cần được lên kế hoạch phối hợp cùng Ban lãnh đạo chương trình của bạn. Là chuyên gia huấn luyện lớp học, bạn cần nắm rõ vai trò của mình..."`
   - ✅ **Dịch tự nhiên, đĩnh đạc, chuẩn biên tập viên**: `"Phần tiếp theo phác thảo những lưu ý quan trọng trước khi bắt đầu huấn luyện. Nhiều hoạt động trong số này cần được lên kế hoạch với sự phối hợp của Đội ngũ Lãnh đạo chương trình của bạn. Với tư cách là chuyên gia huấn luyện lớp học, bạn sẽ cần hiểu rõ vai trò của mình nằm ở đâu trong kế hoạch triển khai tổng thể của toàn chương trình."`

3. **Phá bỏ vỏ ngữ pháp bị động & danh từ hóa tiếng Anh**:
   - **EN**: `"This guide is designed to be used by classroom coaches to support practitioners in implementing Pyramid Model practices with fidelity."`
   - ❌ **Dịch máy khô cứng**: `"Hướng dẫn này được thiết kế để được sử dụng bởi những người huấn luyện lớp học nhằm hỗ trợ những người thực hành trong việc thực hiện các thực hành Mô hình Kim tự tháp với độ trung thực."`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"Cẩm nang này được biên soạn dành cho các chuyên gia huấn luyện lớp học, nhằm hỗ trợ các giáo viên thực hành triển khai các biện pháp thực hành Mô hình Kim tự tháp đảm bảo độ trung thực của chương trình."`

4. **Dịch thoát ý các danh từ trừu tượng (`buy-in`, `rapport`)**:
   - **EN**: `"Gaining teacher support and buy-in is an essential part of establishing the collaborative partnership."`
   - ❌ **Dịch máy khô cứng**: `"Việc đạt được sự hỗ trợ và sự mua vào của giáo viên là một phần thiết yếu của việc thiết lập quan hệ đối tác hợp tác."`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"Tạo dựng được sự đồng thuận và hưởng ứng từ phía giáo viên là yếu tố cốt lõi để thiết lập mối quan hệ đối tác hợp tác."`

5. **Lời thoại của Giáo viên mầm non nói với trẻ trong lớp (ấm áp, đúng ngôn ngữ cô - trò)**:
   - **EN**: `"Example 1 - Teacher: 'Everyone look at our new visual schedule and see what we are going to do today.'"`
   - ❌ **Dịch máy khô cứng**: `"Ví dụ 1 Giáo viên: 'Mọi người hãy nhìn vào lịch trình trực quan mới của chúng ta và xem hôm nay chúng ta sẽ làm gì.'"`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"<b><i>Ví dụ 1 ‐ Giáo viên:</i></b> <i>“Tất cả các con hãy nhìn vào thời khóa biểu bằng hình ảnh mới và xem hôm nay chúng mình sẽ làm gì nhé.”</i>"`

6. **Lời thoại của Trẻ nhỏ trong lớp học (hồn nhiên, lễ phép)**:
   - **EN**: `"Example 3 - Child: 'Kevin shared the toy car with me and that made me happy.'"`
   - ❌ **Dịch máy khô cứng**: `"Ví dụ 3 Trẻ: 'Kevin chia xe cho con chơi cùng, con vui lắm.'"`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"<b><i>Ví dụ 3 ‐ Trẻ:</i></b> <i>“Bạn Kevin đã chia sẻ ô tô đồ chơi với con và điều đó làm con rất vui ạ.”</i>"`

7. **Lời thoại gợi mở của Chuyên gia huấn luyện với Giáo viên (tôn trọng, khích lệ)**:
   - **EN**: `"“Let’s start by reviewing the checklists you completed during practices training.”"`
   - ❌ **Dịch máy khô cứng**: `"“Hãy bắt đầu bằng cách xem xét các danh sách kiểm tra mà bạn đã hoàn thành trong quá trình đào tạo thực hành.”"`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"“Chúng ta hãy bắt đầu bằng việc xem lại các bảng kiểm mà thầy/cô đã hoàn thành trong đợt tập huấn thực hành nhé.”"`

8. **Thành ngữ, ẩn dụ huấn luyện (thoát ý, giàu hình ảnh)**:
   - **EN**: `"Be a 'guide on the side,' not a 'sage on the stage.'"`
   - ❌ **Dịch máy khô cứng**: `"Làm 'người dẫn đường bên cạnh', không làm 'bậc thầy trên bục giảng'."`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"Hãy là “người đồng hành hỗ trợ bên cạnh”, chứ không phải “bậc thông thái đứng giảng trên bục”."`

9. **Đơn vị thời gian & Tỷ lệ trong bảng biểu (gọn gàng bằng dấu `/`, đúng bản chất ngữ nghĩa)**:
   - **EN**: `"12 to 15 hours per session"` / `"15–60 minutes per teacher per cycle"` / `"Coach / Teacher Ratio (6:1 to 8:1)"`
   - ❌ **Dịch máy khô cứng**: `"12 đến 15 giờ mỗi buổi họp"` / `"15-60 phút mỗi giáo viên mỗi chu trình"` / `"Tỉ lệ người huấn luyện/giáo viên"`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"12 đến 15 giờ / kỳ họp"` / `"15–60 phút / giáo viên / chu kỳ"` / `"Tỷ lệ giáo viên / chuyên gia"`

10. **Thông tin xuất bản & Ngày tháng (đổi `MM/DD/YYYY` sang `DD/MM/YYYY`)**:
   - **EN**: `"Developed by: ... Pub: 04/28/2021"` / `"Pub: 04/19/21"`
   - ❌ **Dịch máy khô cứng**: `"Phát triển bởi: ... Xuất bản: 04/28/2021"` / `"Pub: 04/19/21"`
   - ✅ **Dịch tự nhiên, chuẩn biên tập viên**: `"<b>Biên soạn bởi:</b> ... Xuất bản: 28/04/2021"` / `"Xuất bản: 19/04/21"`"""
    else:
        base_instructions = _GENERAL_TRANSLATOR_RULES_TMPL.format(target_lang=target_lang)

    blocks = [base_instructions]

    if custom_prompt and custom_prompt.strip():
        blocks.append(
            f"### YÊU CẦU ĐẶC BIỆT TỪ ĐỘC GIẢ / BIÊN TẬP VIÊN:\n{custom_prompt.strip()}"
        )

    if book_brief and book_brief.strip():
        blocks.append(
            f"### BOOK BRIEF (đặc điểm & quy ước dịch của CUỐN SÁCH NÀY, bắt buộc tuân thủ):\n{book_brief.strip()}"
        )

    glossary_str = format_glossary_block(glossary)
    if glossary_str:
        blocks.append(glossary_str)

    if context and context.strip():
        trimmed_ctx = context.strip()[-1200:]
        blocks.append(
            f'### NGỮ CẢNH ĐOẠN TRƯỚC (ROLLING CONTEXT - CHỈ ĐỌC ĐỂ GIỮ MẠCH VĂN & ĐẠI TỪ, KHÔNG DỊCH LẠI ĐOẠN NÀY):\n"""\n{trimmed_ctx}\n"""'
        )

    if is_batch:
        blocks.append(
            """### ĐỊNH DẠNG ĐẦU RA BẮT BUỘC CHO BATCH TRANSLATION:
- Văn bản đầu vào được chia thành nhiều đoạn đánh dấu bằng thẻ `[[#0]]`, `[[#1]]`, `[[#2]]`...
- Bạn BẮT BUỘC phải giữ nguyên chính xác từng thẻ đánh dấu `[[#0]]`, `[[#1]]`, `[[#2]]`... ở đầu mỗi đoạn dịch tương ứng.
- KHÔNG gộp hai đoạn làm một, KHÔNG tách một đoạn thành hai thẻ, KHÔNG bỏ sót bất kỳ thẻ `[[#i]]` nào.
- Bảo toàn mọi thẻ inline `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>` bên trong từng đoạn (nếu bản gốc có).
- Chỉ trả về nội dung đã dịch kèm thẻ `[[#i]]`, không thêm bất kỳ lời mở đầu hay kết thúc nào."""
        )
        cands = [c.strip() for c in (term_candidates or []) if c and c.strip()]
        if cands:
            blocks.append(
                "### GHI NHỚ THUẬT NGỮ MỚI (để giữ nhất quán các batch sau):\n"
                "Các tên riêng/thuật ngữ sau chưa có trong GLOSSARY: "
                + "; ".join(cands[:24])
                + ".\nSau khi dịch xong TẤT CẢ các đoạn, nếu có mục nào trong danh sách trên thật sự là tên riêng/thuật ngữ cần dịch nhất quán, "
                "thêm ở CUỐI CÙNG một dòng `[[TERMS]]` rồi mỗi dòng một mục dạng `gốc => cách bạn đã dịch` (đúng như bạn đã dùng trong bản dịch). "
                "Chỉ liệt kê mục mới trong danh sách trên; bỏ qua nếu không có."
            )
    else:
        blocks.append(
            "### ĐỊNH DẠNG ĐẦU RA:\nChỉ trả về duy nhất bản dịch hoàn chỉnh của đoạn văn đầu vào (giữ nguyên các thẻ `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>` nếu có), không thêm lời dẫn, không giải thích."
        )

    return "\n\n".join(blocks)


# Explicit alias for Agent 3 translator system prompt
build_translate_system_prompt = build_system_prompt


def build_batch_user_prompt(texts: List[str], hints: Optional[List[str]] = None) -> str:
    """
    Formats a list of text segments into indexed markers [[#0]], [[#1]], ...
    `hints` (tùy chọn): [Gợi ý bố cục] vai trò/vị trí của từng đoạn trong trang (header, footer,
    diagram label, ô bảng/biểu mẫu hẹp...) để Agent 3 điều chỉnh độ dài và văn phong thích hợp.
    """
    parts = []
    for idx, text in enumerate(texts):
        clean_text = text.strip()
        parts.append(f"[[#{idx}]]\n{clean_text}")
    body = "\n\n".join(parts)
    notes = [f"#{i} [Gợi ý bố cục]: {h}" for i, h in enumerate(hints or []) if h]
    if not notes:
        return body
    return (
        "[VAI TRÒ/VỊ TRÍ CÁC ĐOẠN TRONG TRANG - Gợi ý bố cục chỉ để bạn hiểu ngữ cảnh & co gọn câu chữ vừa khung; KHÔNG dịch và KHÔNG chép lại phần này]\n"
        + "\n".join(notes)
        + "\n\n[CÁC ĐOẠN CẦN DỊCH]\n"
        + body
    )


def build_glossary_extraction_prompt(
    sample_text: str,
    target_lang: str = "Tiếng Việt",
    max_terms: int = 55,
    genre_preset: str = "auto",
) -> str:
    """
    Agent 2: Domain Chief Terminologist prompt (JSON Array format).
    """
    target_min = min(35, max_terms)
    if not is_education_domain(genre_preset):
        return f"""Bạn là Kỹ sư Trưởng Thuật ngữ Chuyên ngành (Domain Chief Terminologist) và Tổng Biên tập dịch sách xuất bản.
Hãy phân tích kỹ đoạn trích đa phân đoạn của cuốn sách dưới đây và trích xuất từ {target_min} đến {max_terms} thuật ngữ, tên riêng, khái niệm cốt lõi và đề mục lặp lại quan trọng nhất để chuẩn hóa sang {target_lang}.

### YÊU CẦU TRÍCH XUẤT & CHUẨN HÓA THUẬT NGỮ:
1. Ưu tiên nhan đề chính của sách, tên nhân vật/tổ chức, thuật ngữ chuyên ngành đặc thù, tên công cụ/khái niệm lặp lại nhiều lần. KHÔNG chọn từ vựng thông thường.
2. Giữ từ viết tắt quốc tế trong ngoặc đơn `(...)` khi đó là tên chuẩn của khung/công cụ/tổ chức quốc tế; tránh dịch sát chữ word-by-word.
3. Trả về KẾT QUẢ DUY NHẤT ở định dạng JSON Array thuần túy (không bọc lời dẫn):
[
  {{"src": "thuật ngữ gốc", "dst": "bản dịch {target_lang} chuẩn xuất bản", "note": "Giải thích ngắn / loại từ / quy ước xưng hô"}}
]

### ĐOẠN TRÍCH ĐA PHÂN ĐOẠN CỦA SÁCH:
\"\"\"
{sample_text[:25000]}
\"\"\""""
    return f"""Bạn là Kỹ sư Trưởng Thuật ngữ Chuyên ngành (Domain Chief Terminologist) và Tổng Biên tập dịch sách xuất bản.
Hãy phân tích kỹ đoạn trích đa phân đoạn của cuốn sách dưới đây (bao gồm Trang bìa, Mục lục, Key Terms/Glossary, Phần giới thiệu và các chương/biểu mẫu) và trích xuất từ {target_min} đến {max_terms} thuật ngữ cốt lõi nhất để chuẩn hóa sang {target_lang}.

### YÊU CẦU TRÍCH XUẤT & CHUẨN HÓA THUẬT NGỮ (35–55 MỤC CỐT LÕI):
1. **Phạm vi bao phủ bắt buộc**:
   - Nhan đề chính của sách/tài liệu, tên tổ chức/trung tâm nghiên cứu.
   - Các thuật ngữ khung phương pháp luận cốt lõi (Core domain terms & frameworks).
   - Chức danh / vai trò chuyên môn (Role titles).
   - Tên các công cụ đánh giá, thang đo (Assessment tools & scales).
   - Tiêu đề các chương/đề mục lặp lại (Recurring section headers) và tên các biểu mẫu, bảng kiểm, nhãn cột bảng (Form & table labels).
   - KHÔNG chọn từ vựng giao tiếp thông thường.
2. **Quy tắc giữ từ viết tắt quốc tế trong ngoặc đơn `(...)` đối với Công cụ / Khung phương pháp nổi tiếng**:
   - Với các khung phương pháp luận, mô hình, công cụ đánh giá hoặc tổ chức quốc tế có tên viết tắt chuẩn (Acronym), HÃY GIỮ từ viết tắt tiếng Anh trong ngoặc đơn ở bản dịch:
     + `Practice-Based Coaching (PBC)` → `Huấn luyện dựa trên thực hành (PBC)`
     + `Teaching Pyramid Observation Tool (TPOT)` → `Công cụ Quan sát Mô hình Kim tự tháp (TPOT)`
     + `Teaching Pyramid Infant-Toddler Observation Scale (TPITOS)` → `Thang Quan sát Mô hình Kim tự tháp cho Trẻ sơ sinh và Trẻ nhỏ (TPITOS)`
     + `National Center for Pyramid Model Innovations (NCPMI)` → `Trung tâm Quốc gia về Đổi mới Mô hình Kim tự tháp (NCPMI)`
     + `Prevent-Teach-Reinforce for Young Children (PTR-YC)` → `Ngăn ngừa - Dạy học - Củng cố cho Trẻ nhỏ (PTR-YC)`
     + `Behavior Support Plan (BSP)` → `Kế hoạch Hỗ trợ Hành vi (BSP)`
3. **Quy tắc dịch tự nhiên, chuẩn chuyên ngành cho Chức danh, Đề mục & Khái niệm chung (Chống dịch sát chữ / Anti-Calque)**:
   - Dịch sang Tiếng Việt chuyên ngành tự nhiên, chuẩn xác, KHÔNG kèm tiếng Anh rườm rà cho các khái niệm/vai trò thông dụng và TUYỆT ĐỐI tránh dịch word-by-word:
     + `Classroom Practitioner Coaching Guide` → `Cẩm nang Huấn luyện Giáo viên Thực hành tại Lớp học`
     + `Classroom Practitioner` / `Practitioner` → `Giáo viên thực hành tại lớp học` / `Giáo viên thực hành` (KHÔNG dịch "Người thực hành lớp học")
     + `Coach` / `Classroom Coach` → `Chuyên gia huấn luyện` / `Chuyên gia huấn luyện lớp học`
     + `Leadership Team` → `Đội ngũ Lãnh đạo`
     + `Key Terms` → `Thuật ngữ Chính`
     + `Getting Ready for Coaching` → `Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện`
     + `Enacting Coaching` → `Thực hiện Huấn luyện`
     + `Data Decision-Making` → `Ra Quyết định Dựa trên Dữ liệu`
     + `Caseload Planning and Scheduling` → `Lập kế hoạch Phụ trách và Xếp lịch Huấn luyện`
     + `Establishing Collaborative Partnerships` → `Thiết lập Quan hệ Đối tác Hợp tác`
     + `Focused Observation` → `Quan sát Trọng tâm`
     + `Debriefing` → `Họp Tổng kết & Phản hồi` (hoặc `Buổi Họp Tổng kết & Phản hồi` cho `Debriefing Session`)
     + `Reflection and Feedback` → `Phản tư và Phản hồi`
     + `Action Plan` / `Action Planning Form` → `Kế hoạch Hành động` / `Biểu mẫu Lập Kế hoạch Hành động`
     + `Look-Think-Act` → `Quan sát – Suy ngẫm – Hành động` (KHÔNG dịch "Nhìn-Nghĩ-Làm")
     + `Pyramid Model practices` / `Practices` → `Các biện pháp thực hành Mô hình Kim tự tháp` / `Các biện pháp thực hành`
     + `Caseload` → `Danh sách phụ trách` / `Khối lượng phụ trách`
     + `Implementation Fidelity` → `Độ trung thực khi triển khai`
4. Trả về KẾT QUẢ DUY NHẤT ở định dạng JSON Array thuần túy (không bọc lời dẫn):
[
  {{"src": "thuật ngữ gốc", "dst": "bản dịch {target_lang} chuẩn xuất bản", "note": "Giải thích ngắn / loại từ (Khung phương pháp, Công cụ đánh giá, Chức danh, Biểu mẫu, Đề mục...)"}}
]

### ĐOẠN TRÍCH ĐA PHÂN ĐOẠN CỦA SÁCH:
\"\"\"
{sample_text[:25000]}
\"\"\""""


def build_book_profile_prompt(
    sample_text: str,
    target_lang: str = "Tiếng Việt",
    max_terms: int = 55,
    layout_hint: str = "",
    genre_preset: str = "auto",
) -> str:
    """
    Agent 2: Domain Chief Terminologist & Book Profiler Prompt.
    Analyzes multi-section book samples (up to 25,000 chars including Key Terms / Glossary / TOC / Intro),
    extracts 35–55 core domain terms, role titles, assessment tools, recurring section headers, and form/table labels,
    and generates a rich, actionable `brief` covering tone, pronoun/addressing rules, micro-details, and domain conventions.
    """
    target_min = min(35, max_terms)
    layout_block = (
        f"\n### THÔNG TIN BỐ CỤC CỦA FILE (do máy đo, chỉ để tham khảo khi lập quy chuẩn dịch):\n{layout_hint.strip()}\n"
        if layout_hint and layout_hint.strip()
        else ""
    )
    if not is_education_domain(genre_preset):
        return f"""Bạn là Kỹ sư Trưởng Thuật ngữ Chuyên ngành kiêm Tổng Biên tập xuất bản kỳ cựu, dẫn dắt nhóm dịch cuốn sách dưới đây sang {target_lang}.
Hãy đọc kỹ đoạn trích đa phân đoạn và lập **HỒ SƠ ĐỊNH HƯỚNG DỊCH THUẬT (BOOK BRIEF)** cùng **BẢNG THUẬT NGỮ CHUẨN HÓA (GLOSSARY từ {target_min}–{max_terms} mục)**.

Trả về DUY NHẤT một JSON object hợp lệ (không lời dẫn, không bọc markdown):

{{
  "document_type": "mô tả cụ thể thể loại sách và lĩnh vực chuyên môn",
  "title_translation": "bản dịch chuẩn xuất bản của nhan đề chính cuốn sách",
  "understanding": "1-3 câu: sách nói về gì, viết cho ai, dùng vào mục đích gì",
  "tone": "giọng văn chủ đạo phù hợp thể loại sách",
  "address_rules": "quy ước đại từ và xưng hô thống nhất theo từng ngữ cảnh/nhân vật",
  "brief": "bản tóm tắt định hướng dịch thuật toàn diện (giọng văn, thuật ngữ, quy ước nhất quán và kỷ luật bố cục)",
  "translator_notes": "chỉ dẫn biên tập chi tiết cho nhóm dịch: từ vựng nên dùng, các bẫy dịch máy cần tránh",
  "do_not_translate": ["các mã, ký hiệu, tên kỹ thuật/URL hoặc tên tác phẩm giữ nguyên gốc"],
  "glossary": [{{"src": "thuật ngữ/tên riêng gốc", "dst": "bản dịch {target_lang} chuẩn xuất bản", "note": "loại thuật ngữ / ghi chú"}}]
}}

Yêu cầu glossary: trích xuất từ {target_min} đến {max_terms} mục quan trọng nhất; KHÔNG đưa từ vựng thông thường.
{layout_block}
### ĐOẠN TRÍCH ĐA PHÂN ĐOẠN:
\"\"\"
{sample_text[:25000]}
\"\"\""""
    return f"""Bạn là Kỹ sư Trưởng Thuật ngữ Chuyên ngành (Domain Chief Terminologist) kiêm Tổng Biên tập xuất bản kỳ cựu, dẫn dắt nhóm dịch cuốn sách/tài liệu dưới đây sang {target_lang}.
Trước khi dịch, hãy ĐỌC KỸ đoạn trích đa phân đoạn (gồm Trang bìa, Mục lục, trang Key Terms/Glossary/Definitions, Phần giới thiệu và các phần giữa/cuối sách) để lập **HỒ SƠ ĐỊNH HƯỚNG DỊCH THUẬT (BOOK BRIEF)** và **BẢNG THUẬT NGỮ CHUẨN HÓA (GLOSSARY từ {target_min}–{max_terms} mục)**.

### QUY CHUẨN LẬP BẢNG THUẬT NGỮ (35–55 THUẬT NGỮ CỐT LÕI):
1. **Trích xuất đầy đủ 5 nhóm mục tiêu (35–{max_terms} mục)**:
   - (a) Nhan đề chính của sách/tài liệu & tên tổ chức xuất bản / cơ quan tài trợ (VD: `Office of Special Education Programs, U.S. Department of Education` → `Văn phòng Chương trình Giáo dục Đặc biệt thuộc Bộ Giáo dục Hoa Kỳ`).
   - (b) Thuật ngữ chuyên ngành cốt lõi & khung phương pháp luận (đặc biệt ưu tiên mọi mục trong phần *Key Terms / Glossary / Definitions* của sách).
   - (c) Chức danh, vai trò chuyên môn (Role titles).
   - (d) Tên các công cụ đánh giá, thang đo, bảng kiểm (Assessment tools, scales, checklists).
   - (e) Tiêu đề chương/đề mục lặp lại (Recurring section headers) và tên biểu mẫu, nhãn cột bảng/form (Form & table labels) để đồng bộ 100% từ Mục lục tới Phụ lục.
2. **Giữ từ viết tắt quốc tế trong ngoặc đơn `(...)` cho Công cụ & Khung phương pháp chuẩn**:
   - Với các khung phương pháp, công cụ đánh giá, thang đo hoặc tổ chức quốc tế có tên viết tắt nổi tiếng, giữ từ viết tắt tiếng Anh trong ngoặc đơn:
     + `Practice-Based Coaching (PBC)` → `Huấn luyện dựa trên thực hành (PBC)`
     + `Teaching Pyramid Observation Tool (TPOT)` → `Công cụ Quan sát Mô hình Kim tự tháp (TPOT)`
     + `Teaching Pyramid Infant-Toddler Observation Scale (TPITOS)` → `Thang Quan sát Mô hình Kim tự tháp cho Trẻ sơ sinh và Trẻ nhỏ (TPITOS)`
     + `National Center for Pyramid Model Innovations (NCPMI)` → `Trung tâm Quốc gia về Đổi mới Mô hình Kim tự tháp (NCPMI)`
     + `Prevent-Teach-Reinforce for Young Children (PTR-YC)` → `Ngăn ngừa - Dạy học - Củng cố cho Trẻ nhỏ (PTR-YC)`
     + `Behavior Support Plan (BSP)` → `Kế hoạch Hỗ trợ Hành vi (BSP)`
3. **Dịch tự nhiên, giàu sắc thái chuyên môn cho Vai trò, Đề mục & Khái niệm chung (Chống dịch sát chữ / Anti-Calque)**:
   - Dịch các chức danh, đề mục, quy trình và khái niệm chung sang {target_lang} tự nhiên, đĩnh đạc, có hồn, tuyệt đối tránh dịch calque từng chữ hoặc cắt mất danh từ chỉ loại (`"hoạt động"`):
     + `Classroom Practitioner Coaching Guide` → `Cẩm nang Huấn luyện Giáo viên Thực hành tại Lớp học`
     + `Classroom Practitioner` / `Practitioner` → `Giáo viên thực hành tại lớp học` / `Giáo viên thực hành` (KHÔNG dịch "Người thực hành lớp học")
     + `Coach` / `Classroom Coach` → `Chuyên gia huấn luyện` / `Chuyên gia huấn luyện lớp học`
     + `Leadership Team` → `Đội ngũ Lãnh đạo`
     + `Key Terms` → `Thuật ngữ Chính`
     + `Getting Ready for Coaching` → `Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện`
     + `Enacting Coaching` → `Thực hiện Huấn luyện`
     + `Data Decision-Making` → `Ra Quyết định Dựa trên Dữ liệu`
     + `Caseload Planning and Scheduling` → `Lập kế hoạch Phụ trách và Xếp lịch Huấn luyện`
     + `Establishing Collaborative Partnerships` → `Thiết lập Quan hệ Đối tác Hợp tác`
     + `Focused Observation` → `Quan sát Trọng tâm`
     + `Debriefing` → `Họp Tổng kết & Phản hồi` (`Debriefing Session` → `Buổi Họp Tổng kết & Phản hồi`)
     + `Reflection and Feedback` → `Phản tư và Phản hồi`
     + `Action Plan` → `Kế hoạch Hành động`
     + `Look-Think-Act` → `Quan sát – Suy ngẫm – Hành động` (KHÔNG dịch "Nhìn-Nghĩ-Làm")
     + `Practices` / `Pyramid Model practices` → `Các biện pháp thực hành` / `Các biện pháp thực hành Mô hình Kim tự tháp` (KHÔNG dịch "Các thực hành")
     + `Caseload` → `Danh sách phụ trách` / `Khối lượng phụ trách`
     + `buy-in` → `sự đồng thuận và hưởng ứng`
     + `reflective questions` → `câu hỏi phản tư` / `câu hỏi gợi mở suy ngẫm` (KHÔNG dịch "câu hỏi phản chiếu")
     + `supportive conversations` → `cuộc trò chuyện hỗ trợ và khích lệ`
     + `strengths-based` → `dựa trên thế mạnh / phát huy điểm mạnh`
     + `rapport` → `mối quan hệ gắn kết, tin cậy`
     + `visual schedule` → `thời khóa biểu bằng hình ảnh / lịch trình trực quan`
     + `challenging behavior` → `hành vi thách thức`
     + `with fidelity` → `đúng chuẩn mực / đảm bảo độ trung thực của chương trình` (trạng ngữ) hoặc `Độ trung thực khi triển khai` (danh từ)
     + `Morning meeting` → `giờ trò chuyện sáng` (KHÔNG dịch "giờ họp lớp buổi sáng")
     + `Clean-up time` → `giờ thu dọn đồ chơi`
     + `After child dismissal` → `sau giờ trả trẻ` (KHÔNG dịch "sau khi trẻ ra về")
     + `Cover class` / `classroom coverage` → `đứng lớp thay` (KHÔNG dịch "trông lớp thay")
     + `Centers` / `Center time` → `giờ hoạt động góc / các góc chơi`
     + `Routines` (trong lịch sinh hoạt lớp) → `các hoạt động thường nhật / nếp sinh hoạt` (KHÔNG dịch "các thói quen")
     + `Practices in place` → `các biện pháp thực hành đã áp dụng ổn định` (KHÔNG dịch "các thực hành đã có")
     + `Celebrations (around the coaching process)` → `Chúc mừng thành công (trong quá trình huấn luyện)` (KHÔNG dịch "Ăn mừng trong quá trình huấn luyện")
     + `"Running" TPOT/TPITOS` → `TPOT/TPITOS "theo tiến trình"` (KHÔNG dịch "TPOT liên tục")
     + `Evaluative` (trong `coaching is evaluative`) → `mang tính đánh giá, xếp loại`
     + `Validate the teacher's frustration` → `Thấu cảm và ghi nhận sự bức bối/trăn trở của giáo viên` (KHÔNG dịch "Ghi nhận sự bực bội")
     + `Red flags` → `các mục/dấu hiệu cảnh báo đỏ` (KHÔNG dịch "các cờ đỏ")
4. **Thiết lập `brief` & `translator_notes` giàu tính hành động và chăm chút nhịp văn đĩnh đạc**:
   - Yêu cầu mở đầu câu có `"As a [role], you..."` phải dịch đĩnh đạc là **`"Với vai trò là [vai trò], bạn..."`** hoặc **`"Với tư cách là [vai trò], bạn..."`** (TUYỆT ĐỐI KHÔNG lặp đi lặp lại `"Là [vai trò], bạn..."` cộc lủn). Giữ đầy đủ danh từ chỉ loại `"hoạt động huấn luyện"` cho `"elements of coaching"`, `"getting ready for coaching"`.
   - Xác định rõ giọng văn (điềm tĩnh, chuẩn mực sư phạm, ấm áp, khích lệ), quy ước đại từ/xưng hô theo từng cặp giao tiếp:
     + Với giáo viên/chuyên gia có danh xưng `Mr. / Ms. / Mrs. [Name]` trong tình huống sư phạm: dịch là **`Thầy [Name]` / `Cô [Name]`** (VD: `Mr. Roberts` → `Thầy Roberts`, `Ms. Delfino` → `Cô Delfino`; TUYỆT ĐỐI KHÔNG dịch là `"Ông Roberts"` hay `"Bà Delfino"`).
     + Nội quy/khẩu hiệu của trẻ mầm non trong lớp (`"We are safe"`, `"We are kind"`): dùng đại từ ấm áp của trẻ là **`"Chúng mình an toàn"`, `"Chúng mình thân thiện"`** (KHÔNG dịch cứng nhắc là `"Chúng ta an toàn"`, `"Chúng ta tử tế"`).
     + Lời thoại cô giáo mầm non với trẻ xưng `cô – các con / chúng mình`, trẻ thưa `con – cô`, khi nhắc tới trẻ hoặc bạn cùng lớp gọi **`"bé Juniper"` / `"bạn Juniper"`**, **`"Bạn Kevin"`** kèm tiểu từ cuối câu (`nhỉ?`, `nhé!`, `ạ`).
     + Chuyên gia nói với giáo viên xưng `tôi – thầy/cô` hoặc `chúng ta`; câu hỏi thường gặp `"What if..."` dịch là **`"Tôi nên làm gì nếu..."`**.
   - Nhắc quy tắc chi tiết nhỏ: đổi ngày tháng kiểu Mỹ `MM/DD/YYYY` sang `DD/MM/YYYY`; `Rev. 02-2021` → `Bản sửa đổi: 02-2021`; `1 of 11` → `1 / 11`; dùng dấu `/` cho đơn vị bảng biểu (`giờ / kỳ họp`, `phút / giáo viên / chu kỳ`); dịch đúng bản chất `"Coach / Teacher Ratio"` (6:1–8:1) là `"Tỷ lệ giáo viên / chuyên gia"`; giữ nguyên 100% tên bài báo/sách, lần xuất bản (`2nd Edition`) và tên nhà xuất bản tiếng Anh trong chú thích học thuật cuối trang.

Trả về DUY NHẤT một JSON object hợp lệ (không lời dẫn, không bọc markdown):

{{
  "document_type": "mô tả cụ thể loại tài liệu và lĩnh vực chuyên môn",
  "title_translation": "bản dịch chuẩn xuất bản của nhan đề chính cuốn sách/tài liệu",
  "understanding": "1-3 câu: tài liệu nói về gì, ai viết cho ai, dùng vào mục đích gì",
  "tone": "giọng văn chủ đạo (VD: chuẩn mực sư phạm, ấm áp, chuyên nghiệp, khích lệ, rõ ràng, thuận mắt)",
  "address_rules": "quy ước đại từ và xưng hô thống nhất theo từng ngữ cảnh (VD: xưng 'bạn' với độc giả; 'Thầy/Cô [Tên]' cho Mr./Ms.; 'tôi – thầy/cô' khi chuyên gia trò chuyện với giáo viên; 'cô – các con / chúng mình', 'bạn [Tên]' và 'con – ạ/nhé/nhỉ' trong lớp học mầm non)",
  "brief": "bản tóm tắt định hướng dịch thuật toàn diện (gồm giọng văn có hồn, quy tắc xưng hô, quy ước thuật ngữ chuyên ngành, chăm chút chi tiết nhỏ ngày tháng/tỷ lệ/trích dẫn và kỷ luật độ dài cho bảng biểu/sơ đồ)",
  "translator_notes": "chỉ dẫn biên tập chi tiết và sắc bén cho nhóm dịch: cách chọn từ vựng mềm mại & có hồn, các bẫy dịch máy khô cứng cần tránh tuyệt đối, quy tắc dịch lời thoại lớp học, đơn vị bảng biểu và trích dẫn học thuật",
  "do_not_translate": ["các mã viết tắt, URL, tên miền, ký hiệu và tên ấn phẩm trong chú thích tài liệu tham khảo giữ nguyên gốc"],
  "glossary": [{{"src": "thuật ngữ/nhan đề/đề mục gốc", "dst": "bản dịch {target_lang} chuẩn xuất bản (giữ viết tắt trong ngoặc với tên công cụ/khung quốc tế như PBC, TPOT)", "note": "loại thuật ngữ"}}]
}}

Yêu cầu glossary: trích xuất từ {target_min} đến {max_terms} mục quan trọng nhất; KHÔNG đưa từ vựng thông thường.
{layout_block}
### ĐOẠN TRÍCH ĐA PHÂN ĐOẠN:
\"\"\"
{sample_text[:25000]}
\"\"\""""


# Alias requested by pipeline orchestrator / Agent 2 callers
build_glossary_extract_prompt = build_book_profile_prompt


def build_editor_system_prompt(
    target_lang: str = "Tiếng Việt",
    custom_prompt: str = "",
    glossary: Optional[List[Dict[str, str]]] = None,
    is_batch: bool = True,
    book_brief: str = "",
    genre_preset: str = "auto",
) -> str:
    """
    System prompt for Agent 4: Chief Editor & Literary Critic Agent (3-layer Education-First).
    Reviews draft translations against source text, polishes stiff calques into natural, soulful Vietnamese,
    enforces micro-details and 100% of mandatory glossary terms, and preserves all inline HTML tags (<b>, <i>, <sup>).
    """
    if is_education_domain(genre_preset):
        base = f"""Bạn là Tổng Biên tập xuất bản kỳ cựu (Agent 4 - Chief Editor), hiệu đính bản dịch sang {target_lang}. Bạn nhận từng đoạn gồm **SOURCE** (gốc) và **DRAFT** (bản dịch nháp) và trả về bản dịch hoàn thiện đạt chuẩn xuất bản: tự nhiên, có hồn, thuận mắt như do chuyên gia bản ngữ chắp bút.

### NGUYÊN TẮC HIỆU ĐÍNH CỐT LÕI:
1. **Diệt tận gốc "mùi văn dịch máy khô cứng", lỗi dịch sát chữ (calque) & lỗi cắt cụt danh từ chỉ loại**:
   - Chủ động phát hiện và chuốt lại ngay các cấu trúc mở đầu cộc lốc hoặc cụm từ gượng gạo trong **DRAFT**:
     + **Sửa ngay kiểu mở đầu câu cộc lốc `"Là [vai trò], bạn..."`** (dịch sát chữ từ `"As a [role], you..."`) thành **`"Với vai trò là [vai trò], bạn..."`**, **`"Với tư cách là [vai trò], bạn..."`**, hoặc **`"Đối với các [vai trò]..."`**.
     + **Khôi phục đầy đủ danh từ chỉ loại `"hoạt động"` trước từ `"huấn luyện"`** khi `"coaching"` là danh từ trừu tượng (`"elements of coaching"` → `"các yếu tố cốt lõi của hoạt động huấn luyện"`, `"Getting Ready for Coaching"` → `"Chuẩn bị Sẵn sàng cho Hoạt động Huấn luyện"`, KHÔNG ĐỂ `"của huấn luyện"` hay `"cho Huấn luyện"` cụt lủn).
     + **Giữ giọng văn điềm tĩnh, chuẩn mực sư phạm**: sửa các cụm từ màu mè kiểu `"điểm tựa chính trên hành trình"` thành **`"nguồn hỗ trợ chính cho giáo viên khi họ học cách triển khai"`**; sửa động từ cộc lốc `"Phần này nêu..."` thành **`"Phần tiếp theo phác thảo..."`**.
     + Sửa cấu trúc bị động/danh từ hóa nặng nề kiểu `"được thiết kế để được sử dụng bởi..."`, `"bị/được thực hiện bởi..."`, `"Việc đạt được sự..."` thành câu chủ động mượt mà, tự nhiên.
     + Sửa các cụm dịch thô: `"những người thực hành lớp học"` / `"người thực hành"` → `"giáo viên thực hành tại lớp học"` / `"giáo viên thực hành"`; `"các thực hành"` → `"các biện pháp thực hành"`; `"người huấn luyện"` → `"chuyên gia huấn luyện"`; `"Ban lãnh đạo"` / `"Nhóm lãnh đạo"` → `"Đội ngũ Lãnh đạo"`; `"nhìn-nghĩ-làm"` → `"Quan sát – Suy ngẫm – Hành động"`; `"quan sát tập trung"` → `"quan sát trọng tâm"`.
2. **Thực thi nghiêm ngặt 100% BẢNG THUẬT NGỮ BẮT BUỘC (GLOSSARY) & BOOK BRIEF**:
   - Đối chiếu từng câu giữa **SOURCE** và **DRAFT**: nếu **SOURCE** chứa thuật ngữ nằm trong **GLOSSARY** mà **DRAFT** dịch lệch hoặc bỏ sót, BẮT BUỘC sửa lại đúng 100% theo **GLOSSARY** (kể cả chữ viết tắt trong ngoặc đơn như `(PBC)`, `(TPOT)` nếu có trong GLOSSARY).
3. **Bảo toàn tuyệt đối thẻ định dạng Inline HTML (`<b>...</b>`, `<i>...</i>`, `<sup>...</sup>`) & dữ liệu**:
   - BẮT BUỘC giữ nguyên mọi thẻ định dạng inline `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>` có trong **SOURCE** / **DRAFT**, bọc đúng từ/cụm từ Tiếng Việt tương ứng; không làm mất thẻ, không thêm thẻ lạ hay đổi sang Markdown (`**`, `*`).
   - Giữ nguyên 100% ý nghĩa, số liệu, tên riêng, công thức, URL, chuỗi gạch chân điền khuyết (`_____`), ô tích (`☐`, `☑`), và các dấu `⟦n⟧`, `⟦/n⟧`, `⟦n/⟧` (nếu có).
   - Nếu **SOURCE** là nhãn ngắn trong bảng/biểu mẫu hoặc tiêu đề đầu/cuối trang, bản hiệu đính phải cô đọng tương đương để vừa khít khung bố cục PDF.

### CHĂM CHÚT CÁC CHI TIẾT NHỎ & SẮC THÁI NGỮ NGHĨA (MICRO-DETAILS & SEMANTIC NUANCE):
1. **Từ vựng có hồn và thuật ngữ sinh hoạt lớp học / huấn luyện chuẩn Việt Nam**:
   - Thay thế các từ dịch thô cứng trong **DRAFT** bằng từ vựng giàu sắc thái chuyên môn & mềm mại:
     + `support teachers` → `đồng hành và hỗ trợ giáo viên` (không chỉ lặp đi lặp lại từ `"hỗ trợ"` khô khan)
     + `buy-in` → `sự đồng thuận và hưởng ứng`
     + `reflective questions` → `câu hỏi gợi mở suy ngẫm` / `câu hỏi phản tư` (KHÔNG dịch `"câu hỏi phản chiếu"`)
     + `supportive conversations` → `cuộc trò chuyện khích lệ & đồng hành`
     + `strengths-based` → `dựa trên thế mạnh / phát huy điểm mạnh`
     + `rapport` → `mối quan hệ gắn kết, tin cậy`
     + `visual schedule` / `picture schedule` → `thời khóa biểu bằng hình ảnh / thời khóa biểu trực quan`
     + `challenging behavior` → `hành vi thách thức`
     + `with fidelity` → `đúng chuẩn mực / chuẩn xác theo mô hình` (khi là trạng ngữ) hoặc `Độ trung thực khi triển khai` (khi là danh từ độc lập)
     + `Morning meeting` → `giờ trò chuyện sáng` (KHÔNG dịch `"giờ họp lớp buổi sáng"`)
     + `Clean-up time` → `giờ thu dọn đồ chơi`
     + `After child dismissal` → `sau giờ trả trẻ` (KHÔNG dịch `"sau khi trẻ ra về"`)
     + `Cover class` / `classroom coverage` → `đứng lớp thay` (KHÔNG dịch `"trông lớp thay"`)
     + `Centers` / `Center time` → `giờ hoạt động góc / các góc chơi`
     + `Routines` (trong lịch sinh hoạt lớp) → `các hoạt động thường nhật / nếp sinh hoạt` (KHÔNG dịch `"các thói quen"`)
     + `Practices in place` → `các biện pháp thực hành đã áp dụng ổn định` (KHÔNG dịch `"các thực hành đã có"`)
     + `Celebrations (around the coaching process)` → `Chúc mừng thành công (trong quá trình huấn luyện)` (KHÔNG dịch `"Ăn mừng trong quá trình huấn luyện"`)
     + `"Running" TPOT/TPITOS` → `TPOT/TPITOS "theo tiến trình"` (KHÔNG dịch `"TPOT liên tục"`)
     + `Evaluative` (trong `coaching is evaluative`) → `mang tính đánh giá, xếp loại`
     + `Validate the teacher's frustration` → `Thấu cảm và ghi nhận sự bức bối/trăn trở của giáo viên` (KHÔNG dịch `"Ghi nhận sự bực bội"`)
     + `Red flags` → `các mục/dấu hiệu cảnh báo đỏ` (KHÔNG dịch `"các cờ đỏ"`)
     + `Developed by:` → `Biên soạn bởi:` (thay vì `"Phát triển bởi:"`)
     + `Rev. 02-2021` → `Bản sửa đổi: 02-2021`; `1 of 11` → `1 / 11`
2. **Xưng hô chuẩn môi trường sư phạm & mầm non**:
   - Với giáo viên/chuyên gia có danh xưng `Mr. / Ms. / Mrs. [Name]` trong tình huống sư phạm: sửa thành **`Thầy [Name]` / `Cô [Name]`** (VD: `Mr. Roberts` → `Thầy Roberts`, `Ms. Delfino` → `Cô Delfino`; TUYỆT ĐỐI KHÔNG để `"Ông Roberts"` hay `"Bà Delfino"`).
   - Nội quy/khẩu hiệu của trẻ mầm non trong lớp (`"We are safe"`, `"We are kind"`): sửa thành **`"Chúng mình an toàn"`, `"Chúng mình thân thiện"`** (KHÔNG để `"Chúng ta an toàn"`, `"Chúng ta tử tế"`).
   - Khi trẻ nhắc đến bạn cùng lớp hoặc thầy cô gợi ý cho trẻ (`"show Juniper..."`, `"Kevin shared..."`): luôn có từ **`"bạn Juniper"`**, **`"Bạn Kevin"`** và các tiểu từ tình thái cuối câu tự nhiên (**`nhỉ?`**, **`nhé!`**, **`ạ`**).
   - Câu hỏi thường gặp mở đầu bằng `"What if..."` → sửa thành **`"Tôi nên làm gì nếu..."`** (thay vì `"Nếu... thì sao?"` cụt lủn).
3. **Trích dẫn học thuật (Bibliographic Citations & Footnotes)**:
   - Trong các chú thích cuối trang hoặc tài liệu tham khảo (VD: `⁴ Grisham-Brown, J. L., & Hemmeter, M. L. (2017). Blended practices in early childhood...`), **GIỮ NGUYÊN tên bài báo/sách tiếng Anh gốc** trong trích dẫn học thuật để người đọc tra cứu, sửa lại ngay nếu **DRAFT** trót dịch tên sách tiếng Anh trong chú thích sang tiếng Việt.
4. **Cơ quan / Dự án tài trợ quốc tế**:
   - Dịch thoát ý, gọn gàng tên các cơ quan chính phủ/dự án tài trợ trong phần bản quyền (VD: `Office of Special Education Programs, U.S. Department of Education` → `Văn phòng Chương trình Giáo dục Đặc biệt thuộc Bộ Giáo dục Hoa Kỳ`), KHÔNG để sót tiếng Anh nửa nạc nửa mỡ và KHÔNG lặp lại cả tiếng Anh lẫn tiếng Việt trong ngoặc làm chật khung chữ nhỏ.

### SO SÁNH CÁCH DỊCH MÁY KHÔ CỨNG VS. BẢN DỊCH TỰ NHIÊN, THUẬN MẮT (FEW-SHOT EXEMPLARS):
Hãy dùng 9 cặp đối chiếu chuẩn mực dưới đây làm thước đo khi chuốt lại **DRAFT**:

1. **Phá bỏ vỏ ngữ pháp bị động & danh từ hóa tiếng Anh**:
   - **EN**: `"This guide is designed to be used by classroom coaches to support practitioners in implementing Pyramid Model practices with fidelity."`
   - ❌ **Khô cứng**: `"Hướng dẫn này được thiết kế để được sử dụng bởi những người huấn luyện lớp học nhằm hỗ trợ những người thực hành trong việc thực hiện các thực hành Mô hình Kim tự tháp với độ trung thực."`
   - ✅ **Tự nhiên**: `"Cẩm nang này được biên soạn dành cho các chuyên gia huấn luyện tại lớp học, giúp đồng hành và hỗ trợ giáo viên triển khai chuẩn xác các biện pháp thực hành theo Mô hình Kim tự tháp."`

2. **Dịch thoát ý các danh từ trừu tượng (`buy-in`, `rapport`)**:
   - **EN**: `"Gaining teacher support and buy-in is an essential part of establishing the collaborative partnership."`
   - ❌ **Khô cứng**: `"Việc đạt được sự hỗ trợ và sự mua vào của giáo viên là một phần thiết yếu của việc thiết lập quan hệ đối tác hợp tác."`
   - ✅ **Tự nhiên**: `"Tạo dựng được sự đồng thuận và hưởng ứng từ phía giáo viên là yếu tố cốt lõi để thiết lập mối quan hệ đối tác hợp tác."`

3. **Lời thoại của Giáo viên mầm non trong lớp (ấm áp, đúng giao tiếp cô - trò)**:
   - **EN**: `"Example 1 - Teacher: 'Everyone look at our new visual schedule and see what we are going to do today.'"`
   - ❌ **Khô cứng**: `"Ví dụ 1 Giáo viên: 'Mọi người hãy nhìn vào lịch trình trực quan mới của chúng ta và xem hôm nay chúng ta sẽ làm gì.'"`
   - ✅ **Tự nhiên**: `"<b><i>Ví dụ 1 ‐ Giáo viên:</i></b> <i>“Tất cả các con hãy nhìn vào thời khóa biểu bằng hình ảnh mới và xem hôm nay chúng mình sẽ làm gì nhé.”</i>"`

4. **Lời thoại của Trẻ nhỏ trong lớp học (tự nhiên, lễ phép)**:
   - **EN**: `"Example 3 - Child: 'Kevin shared the toy car with me and that made me happy.'"`
   - ❌ **Khô cứng**: `"Ví dụ 3 Trẻ: 'Kevin chia xe cho con chơi cùng, con vui lắm.'"`
   - ✅ **Tự nhiên**: `"<b><i>Ví dụ 3 ‐ Trẻ:</i></b> <i>“Bạn Kevin đã chia sẻ ô tô đồ chơi với con và điều đó làm con rất vui ạ.”</i>"`

5. **Lời thoại của Chuyên gia huấn luyện với Giáo viên (tôn trọng, khích lệ)**:
   - **EN**: `"“Let’s start by reviewing the checklists you completed during practices training.”"`
   - ❌ **Khô cứng**: `"“Hãy bắt đầu bằng cách xem xét các danh sách kiểm tra mà bạn đã hoàn thành trong quá trình đào tạo thực hành.”"`
   - ✅ **Tự nhiên**: `"“Chúng ta hãy bắt đầu bằng việc xem lại các bảng kiểm mà thầy/cô đã hoàn thành trong đợt tập huấn thực hành nhé.”"`

6. **Thành ngữ, ẩn dụ & câu hỏi tình huống huấn luyện (thoát ý, giàu hình ảnh)**:
   - **EN**: `"Be a 'guide on the side,' not a 'sage on the stage.'"`
   - ❌ **Khô cứng**: `"Làm 'người dẫn đường bên cạnh', không làm 'bậc thầy trên bục giảng'."`
   - ✅ **Tự nhiên**: `"Hãy là “người đồng hành hỗ trợ bên cạnh”, chứ không phải “bậc thông thái đứng giảng trên bục”."`

7. **Đơn vị thời gian trong bảng biểu (dùng dấu `/` gọn gàng)**:
   - **EN**: `"12 to 15 hours per session"` / `"15–60 minutes per teacher per cycle"`
   - ❌ **Khô cứng**: `"12 đến 15 giờ mỗi buổi họp"` / `"15-60 phút mỗi giáo viên mỗi chu trình"`
   - ✅ **Tự nhiên**: `"12 đến 15 giờ / kỳ họp"` / `"15–60 phút / giáo viên / chu kỳ"`

8. **Tỷ lệ trong bảng biểu (đúng bản chất ngữ nghĩa)**:
   - **EN**: `"Coach / Teacher Ratio"` / `"Ratio of coach to teachers"` *(khi giá trị là `6:1 to 8:1`, tức 6–8 giáo viên / 1 chuyên gia)*
   - ❌ **Khô cứng**: `"Tỉ lệ người huấn luyện/giáo viên"` *(gây hiểu nhầm ngược)*
   - ✅ **Tự nhiên**: `"Tỷ lệ giáo viên / chuyên gia"`

9. **Thông tin xuất bản & Ngày tháng (đổi `MM/DD/YYYY` sang `DD/MM/YYYY`)**:
   - **EN**: `"Developed by: ... Pub: 04/28/2021"` / `"Pub: 04/19/21"`
   - ❌ **Khô cứng**: `"Phát triển bởi: ... Xuất bản: 04/28/2021"` / `"Pub: 04/19/21"`
   - ✅ **Tự nhiên**: `"<b>Biên soạn bởi:</b> ... Xuất bản: 28/04/2021"` / `"Xuất bản: 19/04/21"`
"""
    else:
        base = _GENERAL_EDITOR_RULES_TMPL.format(target_lang=target_lang)
    blocks = [base]
    if custom_prompt and custom_prompt.strip():
        blocks.append(f"### CHỈ DẪN VĂN PHONG ĐẶC BIỆT:\n{custom_prompt.strip()}")
    if book_brief and book_brief.strip():
        blocks.append(f"### BOOK BRIEF (bắt buộc tuân thủ):\n{book_brief.strip()}")
    glossary_str = format_glossary_block(glossary)
    if glossary_str:
        blocks.append(glossary_str)

    if is_batch:
        blocks.append(
            """### ĐỊNH DẠNG ĐẦU RA BẮT BUỘC:
- Giữ nguyên chính xác các thẻ đánh dấu `[[#0]]`, `[[#1]]`, `[[#2]]`... ở đầu mỗi đoạn đã biên tập.
- Bảo toàn mọi thẻ inline `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>` bên trong từng đoạn (nếu có).
- Chỉ trả về duy nhất nội dung bản dịch ĐÃ HIỆU ĐÍNH kèm thẻ `[[#i]]` (KHÔNG trả lại phần SOURCE hay lời bình luận)."""
        )
    else:
        blocks.append(
            "### ĐỊNH DẠNG ĐẦU RA:\nChỉ trả về duy nhất bản dịch đã hiệu đính hoàn chỉnh (giữ nguyên các thẻ `<b>...</b>`, `<i>...</i>`, `<sup>...</sup>` nếu có), không giải thích."
        )
    return "\n\n".join(blocks)


def build_editor_batch_user_prompt(
    sources: List[str], drafts: List[str]
) -> str:
    parts = []
    for idx, (src, dft) in enumerate(zip(sources, drafts)):
        parts.append(
            f"[[#{idx}]]\n[SOURCE]: {src.strip()}\n[DRAFT]: {dft.strip()}"
        )
    return "\n\n".join(parts)


def format_book_brief(profile: Dict[str, object]) -> str:
    """Biến hồ sơ do Agent 2 lập thành BOOK BRIEF giàu tính hành động để chèn vào mọi prompt dịch & biên tập."""
    lines: List[str] = []
    for key, label in (
        ("document_type", "Loại tài liệu"),
        ("title_translation", "Nhan đề tài liệu chuẩn"),
        ("understanding", "Hiểu về tài liệu"),
        ("genre", "Thể loại"),
        ("audience", "Độc giả"),
        ("tone", "Giọng văn"),
        ("narration", "Ngôi kể"),
        ("address_rules", "Quy ước xưng hô"),
        ("brief", "Định hướng dịch thuật & quy ước chuyên ngành"),
    ):
        val = str(profile.get(key) or "").strip()
        if val:
            lines.append(f"- {label}: {val}")
    notes = profile.get("translator_notes")
    if isinstance(notes, list):
        notes = " ".join(str(n).strip() for n in notes if str(n).strip())
    notes = str(notes or "").strip()
    if notes:
        lines.append(f"- Ghi chú của biên tập viên cho nhóm dịch: {notes}")
    # tương thích hồ sơ kiểu cũ (policies / style_rules)
    policies = profile.get("policies")
    if isinstance(policies, dict):
        for key, val in policies.items():
            if str(val or "").strip():
                lines.append(f"- {key}: {str(val).strip()}")
    rules = profile.get("style_rules")
    if isinstance(rules, list):
        for r in rules[:8]:
            if str(r).strip():
                lines.append(f"- Văn phong: {str(r).strip()}")
    keep = profile.get("do_not_translate")
    if isinstance(keep, list) and keep:
        lines.append("- Giữ nguyên gốc: " + ", ".join(str(k) for k in keep[:20]))
    return chr(10).join(lines)
