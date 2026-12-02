# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Phùng Văn Thanh Cao
- MSSV: 2A202603741
- Link repo và commit code đã chạy: https://github.com/ththanh8888/K5-L3B-Track3-Day18-PhungVanThanhCao-2A202603741-MemorySystems4Agent.git - commit: 2ff7662
- Môi trường: Python 3.13.14, Windows 10 Pro (PowerShell 5.1), chạy offline, không cần API key.
- Cài đặt và chạy (từ root repo):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q
python lab/tools/test_lab.py lab/tests/student -q
python lab/src/benchmark.py
```

## Thiết kế CP1–CP3

**Ba lớp memory.**

| Lớp | Nơi lưu | Vòng đời | Dùng ở |
|---|---|---|---|
| Short-term (recent messages) | `CompactMemoryManager.state[...]["messages"]` | Trong một thread, trên RAM | Baseline và Advanced |
| Compact summary | `CompactMemoryManager.state[...]["summary"]` | Trong một thread, thay phần lịch sử cũ | Advanced |
| Persistent profile | `state/profiles/<user_id>/User.md` | Qua mọi thread và mọi instance | Advanced |

**Estimator** (`estimate_tokens`): `ceil(len(text.strip()) / 4)`, chuỗi rỗng/chỉ khoảng trắng = 0. Một hàm duy nhất dùng cho cả hai agent, cho compact và benchmark, nên các số liệu so sánh được với nhau.

**Hồ sơ `User.md`** (`UserProfileStore`): mỗi user một file. Định dạng markdown mỗi dòng một fact theo `PROFILE_FIELDS`, ví dụ `- location (Nơi ở hiện tại): Huế`. `render_profile` / `parse_profile` đọc ghi qua lại. `edit_text` chỉ thay lần xuất hiện đầu tiên và trả `False` khi không thấy chuỗi. `upsert_facts` chỉ ghi file khi nội dung thực sự đổi.

**Bảo vệ đường dẫn** (`path_for`): user id phải khớp `[\w\-]+`, nếu không thì `ValueError`. Sau đó kiểm tra thêm đường dẫn đã resolve phải nằm trong `root_dir`. `../../outside`, `..\outside`, `C:/outside` đều bị từ chối.

**Trích fact** (`extract_profile_updates`), xử lý theo câu rồi theo mệnh đề:

- Câu kết thúc bằng `?` không sinh fact.
- Mệnh đề được tách theo `, ; :` và `nhưng / chứ / dù`. Mệnh đề có phủ định (`không`, `đừng`), nhiễu (`đùa`, `chỉ là`, `đi họp`) hoặc thông tin cũ (`lúc đầu`, `trước đó`, `ví dụ cũ`) bị bỏ. Vì vậy "Mình không còn ở Đà Nẵng, giờ mình chuyển sang sống ở Huế" chỉ giữ Huế, và "Hà Nội chỉ là nơi đi họp" không sinh fact.
- Câu điều kiện "Nếu ..." không được đổi tên, nơi ở hay nghề.
- Giá trị là từ để hỏi (`gì`, `đâu`, `nào`, ...) bị loại.
- Nơi ở dùng `find_known_locations` kèm tín hiệu `ở / sống / nơi ở`. Khi có "từ X sang Y" thì lấy Y.

**Correction** (`merge_profile_updates`): field đơn giá trị (tên, nơi ở, nghề, đồ uống, món ăn, thú cưng) thì giá trị mới thay giá trị cũ, nên hồ sơ không còn lưu fact hết hiệu lực. `interests` cộng dồn không trùng. `response_style` giữ tối đa 3 phát biểu gần nhất, vì các preference này bổ sung cho nhau chứ không mâu thuẫn.

**Compact** (`CompactMemoryManager`): sau mỗi `append`, nếu `estimate(summary) + Σ estimate(messages) > threshold_tokens` và số message > `keep_messages`, phần cũ được nén:

- fact trích từ phần cũ được gộp vào `facts` của thread, nên fact từ các lần nén trước không mất;
- thêm ghi chú ngắn (≤ 80 ký tự mỗi message), chỉ giữ 6 ghi chú gần nhất;
- `summary` được render lại từ facts và notes;
- giữ nguyên chính xác `keep_messages` message gần nhất;
- counter chỉ tăng khi thực sự có phần bị nén, và mỗi thread có state riêng.

**Hai agent.** Cả hai dùng chung `answer_from_facts`: hàm nhận diện field được hỏi và chỉ in giá trị hiện hành, không lặp lại câu hỏi của user. Vì vậy chênh lệch kết quả đến từ memory, không đến từ cách sinh câu trả lời.

- `BaselineAgent`: fact chỉ lấy từ lịch sử của thread đang dùng. Không tạo `User.md`. Prompt mỗi lượt là toàn bộ lịch sử thread cộng tin nhắn hiện tại.
- `AdvancedAgent._reply_offline`: trích fact → `upsert_facts` vào `User.md` → append user → đo prompt (`User.md` + summary + recent, gồm tin nhắn hiện tại đúng một lần) → trả lời từ `User.md` đọc trên đĩa → append assistant → cộng counter.
- Lịch sử Advanced được lưu theo khóa `user_id::thread_id`, nên hai user dùng trùng tên thread không thấy tin nhắn của nhau.

## Hai bảng benchmark CP4

Log chạy thật: [`lab/results/benchmark.txt`](../../lab/results/benchmark.txt). Cấu hình mặc định: threshold 600 token, keep 4 message.

**Standard** (10 conversations, 101 turns, 14 recall questions)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|----------|------|-------|-------|------|-----|---|
| Baseline | 3146 | 13988 | 0.000 | 1.00 | 0   | 0 |
| Advanced | 3453 | 28719 | 1.000 | 5.00 | 707 | 0 |

**Long-Context Stress** (1 conversation, 16 turns, 3 recall questions)

| Agent    | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|----------|------|-------|-------|------|-----|----|
| Baseline | 2778 | 22434 | 0.000 | 1.00 | 0   | 0  |
| Advanced | 2940 | 9715  | 1.000 | 5.00 | 631 | 14 |

**Công thức quality (0–5)** (`heuristic_quality`):

```
quality = 3 × (số chuỗi kỳ vọng xuất hiện / số chuỗi kỳ vọng)
        + 1 nếu câu trả lời ≤ 120 token ước lượng (ngắn gọn)
        + 1 nếu có ít nhất một dòng bullet
câu trả lời rỗng = 0
```

Đây là heuristic đếm chuỗi và định dạng, **không phải** đánh giá ngữ nghĩa của model thật. Baseline vẫn được 1 điểm chỉ vì trả lời ngắn.

**Recall** (`recall_points`): chuẩn hóa NFC và `casefold()` cả câu trả lời lẫn chuỗi kỳ vọng. Đủ tất cả chuỗi = 1, một phần = 0.5, không có hoặc expected rỗng = 0. Chỉ hàm chấm đọc `expected_contains`; agent chỉ nhận câu hỏi.

**Phạm vi đo** (`run_agent_benchmark`):

- Mỗi conversation dùng một thread huấn luyện riêng. Ngay sau đó, mỗi câu recall dùng một thread mới chưa có message.
- Agent tokens, prompt tokens và compactions được cộng trên **mọi** thread, gồm cả thread recall.
- Memory growth là tổng (kích thước `User.md` sau − trước) của các user trong suite.
- Hồ sơ không bị xóa giữa các conversation của cùng suite.

**State sạch** (`run_suite`): mỗi cặp (suite, agent) chạy trong một `tempfile.TemporaryDirectory` riêng qua `dataclasses.replace(config, state_dir=...)`, tự xóa khi xong. Benchmark chạy hai lần liên tiếp cho output giống hệt từng byte (đã so bằng `diff`).

## Phân tích và test CP5

**Recall qua instance mới.** Advanced trả lời từ `User.md` đọc trên đĩa ở mỗi lượt, không từ dict trên RAM. Test `test_advanced_recalls_after_instance_restart` và test cá nhân `test_cross_session_recall` đều tạo một `AdvancedAgent` mới rồi hỏi ở thread mới. Baseline có recall 0.000 vì mọi câu recall đều ở thread mới, đúng vai trò đối chứng.

**Vì sao Advanced tốn hơn ở hội thoại ngắn.** Ở Standard, Advanced xử lý 28719 prompt token, gần gấp đôi Baseline (13988):

- Mỗi lượt Advanced mang thêm toàn bộ `User.md` (đo được 144 token ở cuối suite Standard, 707 byte).
- Mỗi conversation chỉ khoảng 10 lượt ngắn, lịch sử chưa lần nào vượt ngưỡng 600 token, nên compact chưa chạy (Compactions = 0) và không bù lại được chi phí hồ sơ.
- Agent tokens only gần bằng nhau (3453 so với 3146). Phần chênh chỉ do câu trả lời recall của Advanced dài hơn, vì nó có nội dung để trả lời.

**Compact ở thread dài.** Ở Stress, mỗi turn dài vài trăm token. Baseline phải xử lý lại toàn bộ lịch sử ở mọi lượt nên prompt tăng theo bậc hai (22434). Advanced nén 14 lần, prompt chỉ còn khoảng summary + 4 message gần nhất + hồ sơ, tổng 9715, **giảm khoảng 57%**, trong khi recall vẫn 1.000. Token hội thoại (agent tokens) gần như không đổi giữa hai agent. Cái compact giảm là **prompt load**, không phải lượng chữ người dùng và agent trao đổi.

**Memory growth.** Hồ sơ tăng 707 byte (Standard) và 631 byte (Stress). Tăng chậm vì field đơn giá trị bị ghi đè, `response_style` chỉ giữ 3 phát biểu. Đây vẫn là chi phí thật: mỗi lượt Advanced đều đọc lại hồ sơ vào prompt. Nếu chuyển sang lưu ghi chú nguyên văn thay vì field, file sẽ phình theo thời gian.

**Rủi ro fact sai và summary mất thông tin.**

- Luật trích fact là heuristic theo từ khóa. Một câu khẳng định nhầm (ví dụ "mình ở Đà Nẵng vài hôm" khi chỉ đi công tác mà không có từ "họp") sẽ ghi đè nơi ở thật, và lỗi đó **bền vững** qua mọi phiên cho tới khi có correction.
- Summary chỉ giữ fact trích được và 6 ghi chú bị cắt 80 ký tự. Chi tiết ngoài `PROFILE_FIELDS` (ví dụ bốn bản tin trong stress test) bị mất dần sau nhiều lần nén.
- So khớp chuỗi không phân biệt "đang ở Huế" với "không còn ở Huế". Vì vậy câu trả lời chỉ in giá trị hiện hành, và test correction kiểm tra cả giá trị **không** được xuất hiện.
- **Recall 1.000 có thể lạc quan:** luật trích được viết sau khi đọc dataset nên dễ khớp đề. Các ca ngoài dataset trong test cá nhân dùng tên, địa danh và nghề khác để kiểm tra phần nào việc này, nhưng chưa thay được một tập đánh giá độc lập.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log [`pytest-student.txt`](../../lab/results/pytest-student.txt): 4 passed; log autograder [`pytest-core.txt`](../../lab/results/pytest-core.txt): 27 passed):

1. `test_user_markdown_read_write_edit`: đọc user chưa có file, ghi và `edit_text` chỉ thay lần đầu, không thấy chuỗi thì `False`, `file_size` khớp số byte UTF-8, correction có cấu trúc thay nghề cũ, user khác không bị ảnh hưởng, ID `../escape` bị từ chối.
2. `test_compact_trigger`: thread dài nén ≥ 2 lần, giữ đúng 2 message cuối theo thứ tự, fact "Thu Trang" ở đầu thread còn trong summary sau nhiều lần nén, summary ngắn hơn phần lịch sử bị thay, thread khác có counter 0.
3. `test_cross_session_recall` (**ca ngoài dataset**: Thu Trang, Hải Phòng → Cần Thơ, data scientist, nhiễu Hà Nội): Baseline quên ở thread mới nhưng nhớ trong thread cũ. Advanced sau khi restart nhớ tên, nơi ở mới, nghề, và không nhắc Hải Phòng hay Hà Nội. Câu "...là gì." không thành fact. User khác không thấy hồ sơ.
4. `test_compact_reduces_prompt_load_on_long_thread`: thread 26 lượt, Advanced có compaction và prompt < 1/2 Baseline, agent tokens hai bên chênh < 20%, vẫn trả lời đúng tên sau khi nén.

**Hai lỗi đã tìm được và sửa.**

- **Fact "gì".** Khi đọc lại hồ sơ trích từ dataset, `favorite_drink` và `pet` bị ghi đè thành `"gì"` từ các câu nhờ nhắc lại không có dấu `?`, như "Bạn thử nhớ lại xem đồ uống yêu thích của mình là gì." hay "...mình nuôi con gì.". Cách sửa: `_clean_value` loại giá trị chứa từ để hỏi. Bằng chứng: hồ sơ cuối của Standard có `cà phê sữa đá` và `corgi tên Bơ`, và test 3 có assertion `favorite_drink` không được tạo từ câu như vậy.
- **`\r\n` trên Windows.** Test 1 fail: `file_size` = 53 nhưng nội dung chỉ 52 byte, vì `Path.write_text` ở chế độ text tự đổi `\n` thành `\r\n` trên Windows. Memory growth vì thế khác nhau giữa các hệ điều hành (trước khi sửa là 717/638 byte, sau khi sửa là 707/631 byte). Cách sửa: đọc ghi `User.md` với `newline=""`. Bằng chứng: test 1 pass, log benchmark mới.

## Bonus và tự đánh giá

Không thực hiện bonus (B1 confidence threshold, B2 memory decay, B3 live mode). Agent chạy offline hoàn toàn. Nhánh live chưa được nối và ném `NotImplementedError` nếu bị bật.

| Mã | Tiêu chí | Tự chấm |
|---|---|---|
| C1 | Estimator dùng chung | 5/5 |
| C2 | CRUD hồ sơ, đường dẫn user | 10/10 |
| C3 | Compact có tác dụng | 15/15 |
| C4 | Baseline và counter | 10/10 |
| C5 | Persistent recall | 15/15 |
| C6 | Correction, nhiễu, tách user | 9/10. Luật nhiễu theo từ khóa, chưa bao phủ mọi cách nói |
| C7 | Định nghĩa chỉ số | 9/10. Quality là heuristic thô |
| C8 | Giao thức benchmark | 10/10 |
| C9 | Test cá nhân | 5/5 |
| C10 | Báo cáo và bằng chứng | 9/10. Chờ điền tên, MSSV, commit |
| | **Tổng bắt buộc** | **97/100** |
| | **Bonus** | **0/10** |

Phần còn thiếu: một tập câu hỏi độc lập lớn hơn để đánh giá trích fact; chưa có confidence hay decay để giảm rủi ro fact sai bền vững.

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI:** Claude Code (Anthropic) hỗ trợ giải đáp các thắc mắc chưa hiểu, giải thích và trả lời câu hỏi.
- **Tự kiểm chứng:** chạy autograder, test cá nhân, `check_frozen.py`, chạy benchmark hai lần và so `diff`; đọc lại hồ sơ trích từ cả hai dataset và các ca correction/nhiễu thay vì chỉ nhìn test xanh.
- **Tài liệu:** `docs/contracts.md`, `docs/CHECKPOINTS.md`, `docs/RUBRIC.md`, `docs/exercises.md`, helper `lab/src/vi_text.py` của đề.
- **Khó khăn và quyết định:**
  - Tách mệnh đề tiếng Việt cho correction ("chứ không còn", "nhưng thực ra") mà không làm vỡ các câu liệt kê. Cách giải quyết: style và interests xử lý ở mức câu, nơi ở và nghề xử lý ở mức mệnh đề.
  - Dùng chung một hàm trả lời cho hai agent, để so sánh chỉ phản ánh khác biệt về memory.
  - Chấp nhận Advanced tốn prompt hơn ở hội thoại ngắn, thay vì hạ ngưỡng compact chỉ để làm đẹp bảng Standard.
