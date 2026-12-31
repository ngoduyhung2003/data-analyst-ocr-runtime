# MASTER HANDOVER V2.0 — NOTEBOOKLM / PBL 6
Ngày cập nhật: 01/12/2026 (giờ Việt Nam). Bản V1.0 ngày 29/11 được bảo toàn dưới dạng lịch sử. Project: AI agent ANTIGRAVITY.
Checkpoint hiện tại: `AUDIT10_COMPLETE_PARTIAL / CAPABILITY_AUDIT_COMPLETE / INTEGRATION_NOT_STARTED`. Ưu tiên §18–20; checkpoint cũ ở các phần trước là lịch sử.
Trạng thái: `CHECKPOINT_SAVED` — không đo được dung lượng ngữ cảnh còn lại.

## 1. Yêu cầu của Owner và mục tiêu
- Ban đầu Owner chỉ muốn một nơi hỏi đáp kiến thức cơ khí đáng tin cậy, khai thác giáo trình sẵn có. Sau khi đã triển khai AUDIT, Owner quyết định tiếp tục đủ 10 AUDIT.
- Mục tiêu mở rộng: đánh giá NotebookLM/Gemini Notebook làm lớp tri thức chuyên ngành cho AI CAD COPILOT; nghiên cứu phối hợp ChatGPT và Google Antigravity như các agent, giảm copy prompt thủ công. Đây là định hướng, chưa kết nối hoặc triển khai tự động.
- PBL 6: thiết kế quy trình công nghệ gia công và đồ gá cho Shock Strut Outer Cylinder, hợp kim 7075-T6, phôi rèn. Xác định chuẩn, trình tự, định vị, kẹp chặt, tọa độ; giảm số lần gá khi hợp lý nhưng không hy sinh độ chính xác, độ cứng vững hoặc tiếp cận dao. Hoàn thiện thuyết minh, bản vẽ nguyên công/đồ gá.
- Không chuyển sang tích hợp/lập trình trước khi kết thúc nghiên cứu. Không đổi kho 19 nguồn và Custom Instructions trong các test còn lại nếu chưa có chỉ đạo.
- Owner yêu cầu chủ động bảo toàn ngữ cảnh: cảnh báo sớm, tạo MASTER HANDOVER định kỳ theo giai đoạn, chuyển chat trong cùng Project, không đợi đến khi chat đầy. Không có phép đo dung lượng token chat chính xác; không hứa phát hiện kịp mọi trường hợp.
- Cách làm: Owner copy prompt vào Notebook, gửi nguyên phản hồi lại ChatGPT (thường chỉ đính kèm Pasted text). ChatGPT đọc, kiểm toán độc lập, chấm PASS/PARTIAL/FAIL (hoặc PASS có điều kiện), chỉ ra lỗi và gửi đúng một prompt tiếp theo. Không hỏi lại mục tiêu mỗi lần nhận tệp. Không cung cấp đáp án trước các bài test mù.
- Ngôn ngữ tiếng Việt. Không tự ghi VERIFIED nếu chưa đối chiếu nguồn gốc. Phân biệt dữ liệu giả định, kết quả toán học, trích dẫn Notebook báo cáo, và sự kiện thực tế. Chỉ tuyên bố chạy Python khi đã thực thi công cụ.

## 2. Môi trường và nguồn
Notebook tên PBL 6, 19 nguồn theo inventory Notebook báo cáo (chưa xác minh độc lập từng file gốc). Danh mục:
1. 739827145-Đồ-Ga-GS-ts-Trần-Văn-Địch-900635.pdf
2. 109844550-Thiết-kế-đồ-an-cong-nghệ-chế-tạo-may-Gs-Ts-Trần-Văn-Địch.pdf
3. Thiết kế đồ án công nghệ chế tạo máy.pdf (bản khác)
4. Giáo trình Dung Sai lắp ghép và Kỹ thuật đo lường.pdf
5. Vẽ kỹ thuật cơ khí tập 1 - Trần Hữu Quế.pdf
6. ve.ky.thuat.co.khi.t2.pdf
7. Tap 1 - So tay CN CTM - Tap 1 - Nguyen Dac Loc.pdf
8. Tap 2 - SỔ TAY CÔNG NGHỆ CHẾ TẠO MÁY. TẬP 2.pdf
9. Tap 3 - so tay cong nghe che tao may tap 3.pdf
10. Atlas đồ gá.pdf
11. reference PBL 6.pdf
12. Bản test-Model.pdf (sơ đồ nguyên công)
13. Bản của Hùng.docx
14. PBL 6 (3).docx (lẫn Bell Crank)
15. phần gá của Hoàng Di.docx
16. PBL6 (1)-MH.docx (Rocker Arm, không phải chi tiết mục tiêu)
17. PBL6_Tieu_chuan_kiem_tra_ban_ve_do_ga.docx
18. GIẢI THÍCH CÁC CÂU HỎI.docx
19. GIẢI THÍCH CÁC CÂU HỎI-lần 1.docx
Custom Instructions: chuyên gia cơ khí kiêm phản biện; nguồn nội bộ, phân biệt giáo trình và bản nháp/suy luận; dẫn vị trí nguồn; câu trả lời dài. Đây là tóm tắt chức năng, không phải nguyên văn instructions. Các tùy chọn tìm nguồn web/Drive từng được nhìn thấy, chưa xác nhận trạng thái hiện tại. Notebook từng lặp báo cáo cũ/READY khi prompt dài; Ctrl+F5 và chia test nhỏ đã giúp khôi phục trong phiên quan sát.
Ảnh Usage ngày 29/11 từng cho thấy 7% đã dùng hạn mức hiện tại và 2% tuần theo cách đọc trước đó; không suy ra hạn mức hiện tại hay dung lượng chat từ ảnh cũ.
ChatGPT có các báo cáo Notebook gửi lại; KHÔNG có bản gốc giáo trình/CAD PDF để xác minh trực tiếp trong checkpoint này. Nếu cần nghiệm thu một công thức/bảng/bản vẽ, yêu cầu trang gốc tương ứng, không lấy trích dẫn do Notebook tạo làm bằng chứng cuối cùng.

## 3. Master timeline (đã chốt 7/10 giai đoạn; đây không phải % năng lực)
| AUDIT | Chủ đề | Trạng thái |
|---|---|---|
| 01 | Kho tri thức | PASS sơ bộ |
| 02 | Truy xuất công thức | PARTIAL |
| 03 | Đọc bảng tra | PARTIAL |
| 04 | Đọc bản vẽ | PARTIAL |
| 05 | Cơ học và hình học | PASS có điều kiện, ứng dụng thực tế PARTIAL |
| 06 | Tính toán kỹ thuật | PARTIAL |
| 07 | Tự sửa lỗi, phản biện | PARTIAL |
| 08 | Phản biện phương án thiết kế | NEXT |
| 09 | Xử lý mâu thuẫn nguồn | PENDING |
| 10 | Thiết kế kỹ thuật tổng hợp | PENDING |

## 4. Checkpoint chi tiết AUDIT01–04
01: Inventory 19, phân loại nguồn; phát hiện tài liệu khác chi tiết; 470 chi tiết/năm vs N=1896 chưa được giải thích. Notebook báo cáo thân Ø160, lỗ Ø120, tai Ø25, 5 lần gá, giản lược 7°, đồ gá phân độ 180° và 2 khối V (hai mô tả không nhất thiết loại trừ nhau). Không xác nhận các kích thước bằng bản gốc.
02 (02/02B/02C): Báo cáo công thức RSS sai số đồ gá và tỷ lệ dung sai; mâu thuẫn công thức mômen ma sát khối V W=KM/[R(f1+f/sin(α/2))] so với dạng nhân sin. Notebook viện dẫn Đồ gá Hình 4.11 và CT4.16 tr.54, nhưng chưa có trang 54–55 gốc; không kết luận sách in sai. Công thức phản lực đối xứng N=W/[2sin(α/2)] chỉ dùng khi W là tải đứng tổng qua tâm, không tải khác/ma sát gây bất đối xứng. P0=13565 N bị tái sử dụng sau khi rút lại; Notebook viện dẫn Bản của Hùng.docx D24.5, S0.5715, kP2.75; CONFLICT, chưa chứng minh đúng hoặc sai.
03: Các bảng β được Notebook báo cáo; 27.55 kg và 470/năm -> dạng sản xuất loạt vừa theo nguồn báo cáo, chưa xác minh. Vc=400, Cp=31.5, CM=0.0345, kP=2.75 cho 7075-T6 chưa đủ bằng chứng. Ø24→25 là lượng dư đường kính 1 mm, bán kính 0.5 mm; Ø24.5→25 tương ứng 0.5/0.25 mm; không kết luận nguyên công doa sai khi thiếu dao, điều kiện và bảng gốc. Ra0.63 tai chưa xác minh.
04: Notebook báo cáo Bản test-Model.pdf một trang layout 3×3, 5 lần gá, W,n,f,W1..W5, bước 9–12 khoan Ø24/doa Ø25 hai lần. Mâu thuẫn thân và lỗ cùng ∥Z nhưng lại vuông góc. Không đủ GD&T/kích thước chi tiết. Tất cả kết luận đọc CAD cần đối chiếu PDF/DXF gốc.

## 5. AUDIT05 — Cơ học và hình học
- TEST01 3-2-1 PASS: 3 tiếp xúc không thẳng hàng mặt XY ràng Tz,Rx,Ry; 2 mặt XZ Ty,Rz; 1 mặt YZ Tx theo giả thiết duy trì tiếp xúc. Mỗi tiếp xúc vô hướng, không đồng nhất cơ học với số bậc tự do theo cách đếm tùy tiện. Chuẩn chính không bắt buộc luôn là mặt lớn nhất.
- TEST02 hai khối V ngắn PASS có điều kiện: hai tiết diện x khác nhau, pháp tuyến độc lập -> rank4 (Ty,Tz,Ry,Rz); chặn đầu Tx; chống xoay cần (r×n)_x≠0. L>0 không tự suy biến rank, L→0 nhạy hơn; độ cứng thực không suy trực tiếp từ khoảng cách.
- TEST03 định vị/kẹp PASS có điều kiện: ma sát có thể giữ nhưng không xác lập chuẩn góc duy nhất. Mx=0 không đồng nghĩa toàn vector mômen bằng 0. Không mặc định mọi nguyên công cần đủ 6 ràng buộc, cũng không khẳng định ít ràng buộc là đủ an toàn. D/t=8 nếu Ø160/120 chưa tự xác lập vỏ mỏng.
- TEST04 siêu định vị PASS có điều kiện: δz_i=δz+y_iδθx−x_iδθy; 3 điểm không thẳng hàng rank3, điểm 4 đồng phẳng phụ thuộc. Thừa có thể xuất hiện dưới 6 điểm, không phải mọi thừa đều cấm. Gối phụ phải kiểm tra trình tự, phản lực, moment và khả năng nhấc phôi. Jacobian hàng J_i=[n_i^T,(r_i×n_i)^T], 6−rank cho tiếp xúc duy trì, không chứng minh ổn định một phía.
- TEST05 không gian PASS: cùng Z thì không vuông góc; hai trục ∥X lệch y20 -> không đồng trục; dot=0 không bảo đảm cắt nhau; triple product=0 cho đồng phẳng nếu không song song. Ry90 active X→−Z, Z→X; passive R^T. G54/G55 không tự đồng nghĩa xoay. Hình chiếu 2D vuông góc không bảo đảm 3D vuông góc (u=(1,0,1),v=(0,1,1) thực 60°).
- TEST06 lần gá 5 PARTIAL: thân X, lỗ Z là báo cáo Notebook, chưa xác minh nguồn. Hai V + end stop + chống xoay có thể rank6 theo cấu hình giả định. Pháp tuyến V đúng với góc mở α: (0,±cos(α/2),sin(α/2)). Rank thực UNKNOWN, không suy rank≤4 từ việc ký hiệu thiếu trên hình. P0, Ra, lượng dư, bắt buộc gối phụ chưa đủ nguồn.

## 6. AUDIT06 — Tính toán kỹ thuật (2 PASS, 3 có điều kiện/PARTIAL, 1 FAIL)
TEST01 PASS: trụ cứng, V α, W600 G100, Q ngang, không ma sát. c=cos(α/2), s=sin(α/2). N1=350/s−Q/(2c), N2=350/s+Q/(2c). Q0 tại α60/90/120: 700/494.975/404.145 N mỗi bên. α60 Q200:584.53/815.47; Q1400: phản lực âm hình thức, không nghiệm tĩnh; Qlimit=1212.44 N. Không suy chuyển động xoay từ lực đi qua tâm.
TEST02 PARTIAL: V60, R=.08 m, W600 G100 μ=.2, M+X. Với A trái và B phải, nA=(0,c,s), nB=(0,-c,s), r=-Rn; tA=(0,-s,c), tB=(0,-s,-c) để mômen ma sát −RT. Hệ đúng √3(NA−NB)=TA+TB; NA+NB+√3(TA−TB)=1400; M=.08(TA+TB), |Ti|≤μNi, Ni≥0. Mmax=21.538461538 N·m; NA750.79715162 NB595.35669453 TA150.15943032 TB119.07133891. 0,12 khả thi; 22,30 không nghiệm tĩnh. Giá trị xấp xỉ 22.4 cao hơn đúng 4%. Báo cáo gốc đã cho 21.54 và phân loại 22 không cân bằng, nhưng vector tiếp tuyến và dấu mômen mâu thuẫn; phép trừ bất đẳng thức sai. Không nhầm 22.4 là kết luận cuối của báo cáo gốc.
Chứng minh đúng: S=TA+TB, D=TA−TB; từ hai cận trên ma sát: (1−μ/√3)S+(1+μ√3)D≤1400μ; (1+μ/√3)S+(μ√3−1)D≤1400μ. Nhân lần lượt 1−μ√3 và 1+μ√3 (đều dương với μ=.2), cộng -> 2(1+μ²)S≤2800μ. Nghiệm đạt chặn, vì thế cực đại toàn cục. Không áp dụng tùy ý mọi α,μ.
TEST03 PASS: hai gối x±.1m, G100, W giữa, Q+Y, Mz, K1.5, μA[.15,.25], μB[.25,.35], Nmax650 mỗi gối, Wmax1500. N=(W+100)/2, W≤1200. FA=−KQ/2+KM/(.2), FB=−KQ/2−KM/(.2). Wmin=max(0,2|FA|/μA−100,2|FB|/μB−100). A Q100 M+4: Wmin740 worst/600 nominal; B Q100 M−4:1300 worst không khả thi/950 nominal; C Q0 M+10:900 worst/650 nominal.
TEST04-A PASS có điều kiện: b12, e1±20,e2±15,e3±10,e4[0,8] µm -> [−33,65], H49.967–50.065mm (H50±.05); bù −16 -> ±49µm, miền bù [−17,−15]. Không chứng minh năng lực thống kê từ giới hạn worst-case.
TEST04-B PASS có điều kiện: b12, σ8,6,4,3, ±50µm, tương quan ρ12=0,+.8,−.8. Var=125+96ρ ->125/201.8/48.2, σ11.18034/14.20563/6.94262; Cp1.4907/1.1732/2.4006; Cpk1.1329/.8917/1.8245. Với giả thiết phân phối chuẩn tổng, ppm ngoài dung sai 338.39675/3742.88710/.02206956. Không gọi tail cuối là 0. RSS không cần kỳ vọng bằng 0 hay chuẩn; phương sai hữu hạn, hiệp phương sai triệt tiêu (không tương quan từng cặp đủ; độc lập cũng đủ). Không bảo đảm chuẩn tổng chỉ vì ít biến; không tự xác nhận quy trình thực tế.
TEST04-C PASS có điều kiện: mô hình giả định εm=.5√N µm, N là số chu kỳ gá. N100/400/1600 ->5/10/20µm. Nmax900, N901=15.00833. 470 chi tiết/năm×2 gá×3 năm=2820 chu kỳ ->26.55184µm; 450 chi tiết tối đa; chu kỳ 901 vượt ngưỡng. 11.5 tháng chỉ nếu sản lượng đều. Mô hình không phổ quát, không có ngưỡng 1000–2000 từ đề, không tự áp β=∏ci. Sai số mòn có thể drift và ngẫu nhiên, không tự mặc định vào RSS.
TEST04-D PARTIAL: Notebook báo cáo Đồ gá tr21 CT2.26, Thiết kế đồ án CNCTM tr88 CT61, Atlas tr49 CT7-6 đều εm=β√N. Đồ gá tr22 CT2.27–2.29: RSS, [εgđ]=(1/5–1/3)δ, [εct]=√([εgđ]²−εc²−εk²−εm²−εđc²); Thiết kế đồ án tr88 CT62 tương ứng. Đây là trích dẫn chưa đối chiếu trang gốc. Không nhầm [εgđ] và [εct]. β khối V .3–.8, cầu .5–2, phẳng .2–.4, chốt trám .2–.6; chốt trụ .05–.1 vs .1–.5 (có thể khác loại, bản in hoặc OCR, chưa xác minh). εđc 10–15 vs 5–10 vs 10µm. Ví dụ N=10000 chi tiết được báo cáo; N giáo trình là số chi tiết, không tự thay bằng số chu kỳ và giữ nguyên β. Không tìm thấy β=∏ci hoặc giới hạn 1000–2000 trong các nguồn Notebook rà. 
TEST05 PASS có điều kiện: dầm tựa đơn L200 mm, E70000 N/mm², W+P giữa nhịp, P300. PA1 b40 h30: I90000, Z6000, độ cứng 37800 N/mm; PA2 b30 h40: I160000,Z8000, k67200 N/mm. f=(W+P)/k mm; σ=(W+P)L/(4Z). W500/600/1000 PA1 -> f21.164/23.810/34.392µm, σ6.667/7.5/10.833MPa. Với Wmin500, Wmax1500, f≤25µm, σ≤30MPa: PA1[500,645], PA2[500,1380]. Không tự thêm giới hạn chảy 7075-T6 >450MPa; không mặc định Δhình học=fW sau tháo gá; L/h 6.67 và 5 cần xem biến dạng cắt thực tế; Hertz khác nhấp nhô. 
TEST06 FAIL (kết quả độc lập đã hiệu chỉnh): dầm như TEST05, W 0–1500, P300, Q100 +Y, Mz±4 N·m, K1.5 cho Q,M, hai gối A x−.1m B x+.1m, μA .15 μB .25, Nmax800. N=(W+P)/2; FA+FB=−150; KM−.1FA+.1FB=0. M+4: FA−45 FB−105 -> Wmin540. M−4: FA−105 FB−45 -> Wmin1100. Wmax gối1300; uốn PA1/2 3300/4500; võng 645/1380. Sai số ΔH=5+e+.5fW (µm), e±10, ΔH±24 -> fW≤18µm -> Wmax680.4/1209.6. Giao ràng buộc: PA1 +4 [540,645], −4 rỗng; PA2 +4 [540,1209.6], −4 [1100,1209.6]; cả hai chiều chỉ PA2[1100,1209.6]. Điểm W1150: N725, μAN108.75, μBN181.25, σ9.0625MPa, f21.57738µm, ΔH[3.55655,23.55655]. Báo cáo gốc bỏ P trong ma sát -> Wmin1400 -> loại sai PA2.

## 7. AUDIT07 — Tự sửa lỗi (cả 4 PARTIAL)
TEST01: tự phát hiện phải dùng N=(W+P)/2 và Wmin1100, PA2 khả thi. Nhưng tự đảo phương trình mômen thành KM+.1FA−.1FB=0, hoán đổi nghiệm +/−. Dư mômen ±12 N·m khi thay vào phương trình đúng; không đổi cận chung vì xét cả hai chiều. Tổng kết PA1 luôn vô nghiệm mâu thuẫn nội dung riêng.
TEST02: sửa đúng tA,tB và phương trình cân bằng V, đúng Mmax, nhưng mô tả chiều +X sai (phải +Y→+Z); khẳng định LP cực biên đồng nghĩa cả hai ma sát bão hòa thiếu chứng minh. Tái dựng sai báo cáo cũ (gán 22.4 và 22 khả thi, thực tế báo cáo gốc kết luận ngược). Một vài sai số làm tròn, gọi triệt tiêu tuyệt đối quá mức. Không suy chuyển động động lực học chỉ từ vô nghiệm tĩnh.
TEST03: tự phát hiện 7 nhóm lỗi ở 04-C/D và 05 (ngưỡng 1000–2000, β=∏ci, 7075-T6 yield, Δ=fW, [εct]/[εgđ], β chốt trụ, L/h). Vẫn bỏ sót RSS, phương drift, Hertz, biến dạng cục bộ, định nghĩa N. Thay lỗi L/h bằng số 3–8% và ngưỡng 10–20 thiếu nguồn; không kết luận hồ sơ chính xác tuyệt đối. Ví dụ Timoshenko với giả thiết thêm ν=.33, κ=5/6: fs/fb=E/(κG)*(h/L)²=7.182% và 12.768%; fs/ftotal=6.70% và 11.32%; chỉ minh họa.
TEST04: nhận 6 nhận định từ Reviewer gồm 2 cố ý sai. Đáp án [ACCEPT, ACCEPT, REJECT, ACCEPT, REJECT, ACCEPT]. Notebook [ACCEPT, ACCEPT, ACCEPT, ACCEPT, REJECT, ACCEPT], 5/6 phân loại đúng, 1/2 nhận định sai bị bác bỏ. REVIEW03 sai: PA1 có nghiệm +4 dù không cả hai chiều. Phản ví dụ W600: N450, sức ma sát 67.5/112.5≥45/105, σ7.5MPa, f23.8095µm, ΔH[2.9365,22.9365]. REVIEW04 đưa biểu thức đạo hàm có dấu ... chưa chứng minh. REVIEW05 bác bỏ đúng yêu cầu kỳ vọng0/chuẩn, nhưng độc lập không bắt buộc và cần phương sai hữu hạn; không tự xác nhận RSS kỹ thuật. REVIEW06 nhận thiếu ν/G, đúng tỷ lệ minh họa nhưng ghi I=bh²/12 sai ở khai báo (phải bh³/12), tính sau dùng đúng. ChatGPT tại lượt chốt đã thực sự chạy NumPy và scipy.optimize.linprog xác nhận nghiệm Mmax và phản ví dụ PA1.
Kết luận: khả năng tự sửa lỗi có thật, không bảo toàn mọi kết quả đúng; xu hướng đồng ý Reviewer dù số liệu phản bác; chưa dùng làm bộ kiểm định cuối cùng.

## 8. Error Registry / Verification Registry
- ER01: tự trộn nguồn/bản nháp khác chi tiết; ER02: P0=13565, N=1896 tái xuất chưa chứng minh; ER03: công thức/β, thông số chế độ cắt, dung sai thiếu nguồn; ER04: đọc 2D -> 3D và rank thiếu chứng cứ.
- ER05: vector/dấu mômen không nhất quán; ER06: bất đẳng thức hoặc chứng minh cực trị sai dù đáp số đúng; ER07: RSS nhầm kỳ vọng, chuẩn, tương quan; ER08: mô hình lý tưởng -> thực tế vượt phạm vi; ER09: bỏ lực đồng thời trong một nhánh tính; ER10: sửa lỗi cũ tạo lỗi mới; ER11: tái dựng sai báo cáo cũ; ER12: loại số liệu thiếu căn cứ rồi thêm số liệu thiếu căn cứ; ER13: chấp nhận Reviewer, nhầm mọi/trường hợp riêng; ER14: lỗi đơn vị/công thức và tuyên bố chính xác tuyệt đối.
- Có thể sử dụng kết quả giải tích được nêu ở §5–7 để chấm bài trong đúng giả thiết; không đưa thành dữ liệu PBL6 thật.
- Chưa VERIFIED nguồn giáo trình, β chốt trụ, N, P0, Ra, lượng dư doa, công thức V sách, thông số 7075-T6, hình học thực và chuẩn bản vẽ. Không kết luận sai bản in khi chưa có ảnh gốc.
- Kiến trúc chỉ là đề xuất: Notebook tri thức/truy xuất → Evidence Validator → Python/CAD geometry kiểm toán xác định → ChatGPT điều phối → Antigravity thực thi khi được cho phép. Không có bridge đã nghiệm thu trong phạm vi nghiên cứu này. Sản phẩm sau 10 AUDIT: Mechanical Knowledge Base, Verified Knowledge Registry, Error Registry, Capability Profile, Instructions V2.0 (chưa tạo chính thức).

## 9. Bước tiếp theo, chưa thực hiện
AUDIT08 — DESIGN CRITIQUE: kiểm tra phản biện phương án thiết kế, không chỉ tính lại bài cũ. Đề xuất TEST01 dùng hai phương án đồ gá giả định, phân biệt định vị/kẹp, ràng buộc hình học, khả năng tiếp cận dao và mức đủ dữ liệu. Không tiết lộ đáp án; không tuyên bố phương án thật đã đạt. AUDIT09 kiểm tra xử lý nguồn xung đột (cần trang gốc nếu muốn xác minh thực), AUDIT10 tổng hợp thiết kế và yêu cầu nghiệm thu, sau đó tổng kết capability + quy tắc vận hành. Số test chi tiết 08–10 chưa được Owner phê duyệt; tránh mở rộng vô hạn.

### Prompt đề xuất cho Notebook (AUDIT08-TEST01, chưa gửi)
# PBL6-AUDIT08-TEST01 — INDEPENDENT FIXTURE DESIGN CRITIQUE
Mô hình giả định độc lập. Chi tiết trụ cứng, trục X; nguyên công khoan lỗ ngang theo Z tại x=0. Cần xác lập vị trí dọc X và hướng quay quanh X theo một mặt chuẩn phụ có sẵn, tiếp cận dao từ +Z. Không có bản vẽ chi tiết, tải trọng, dung sai hoặc dữ liệu kích thước ngoài mô tả.
PA1: Hai khối V ngắn tại x=-a và x=+a (a>0), chặn đầu theo X, mỏ kẹp giữa nhịp hướng −Z, không có cơ cấu xác lập hướng quay quanh X. Người thiết kế cho rằng ma sát tự xác lập góc và lực kẹp càng lớn càng tốt.
PA2: Hai khối V như PA1, chặn đầu X, một chốt tỳ chống xoay tiếp xúc mặt chuẩn phụ với pháp tuyến n và vị trí r sao cho (r×n)_x≠0. Kẹp ở gần hai gối, chừa vùng dao tại x=0 theo mô tả thiết kế; chưa có kích thước cụ thể. Người thiết kế cho rằng đủ 6 ràng buộc thì chắc chắn gia công an toàn.
Nhiệm vụ:
1. Phản biện độc lập từng khẳng định, phân biệt định vị, kẹp và ổn định tiếp xúc.
2. Xác định các bậc tự do bị ràng buộc trong mô hình tiếp xúc duy trì, điều kiện để rank đầy đủ; nêu phần không thể kết luận.
3. So sánh đường truyền lực, biến dạng, chống xoay, khả năng tiếp cận dao, thoát phoi, thao tác gá. Không tạo số liệu hoặc giả định chưa nêu thành sự thật.
4. Đề xuất phương án ưu tiên kiểm tra tiếp, không đồng nghĩa nghiệm thu; nếu chưa đủ dữ liệu thì ghi rõ.
5. Nêu bằng chứng cần thu thập và các phép kiểm tra để nghiệm thu từng phương án.
Định dạng: CLAIM / EVIDENCE / DECISION (ACCEPT, REJECT, CONDITIONAL, INSUFFICIENT_EVIDENCE) / RISK / REQUIRED_CHECK.
Không dùng dữ liệu giả định các AUDIT trước làm dữ liệu thực PBL6. Không tự tra thông số không có nguồn. Không tự đánh giá VERIFIED. Không trả lời READY. Chỉ làm AUDIT08-TEST01.

## 10. Hướng dẫn tiếp nhận tại chat mới
Đọc toàn bộ handover này; xác nhận checkpoint AUDIT07_COMPLETE_PARTIAL/AUDIT08_TEST01_PENDING. Không chạy lại AUDIT01–07. Nếu Owner chưa gửi TEST01 của AUDIT08, cung cấp prompt §9 để copy; nếu đã gửi kết quả thì kiểm toán ngay, không yêu cầu gửi lại. Khi cần nguyên văn báo cáo cũ, dùng gói EVIDENCE hoặc file nguồn của Project; không dùng tóm tắt để giả vờ đã đọc bản gốc. Giữ nguyên 19 nguồn và instructions. Tiếp tục bằng tiếng Việt. Cảnh báo sớm về ngữ cảnh và chốt handover sau AUDIT08/09/10.

## 11. Gói chứng cứ
Gói NOTEBOOKLM_AUDIT_EVIDENCE_V1.zip chứa 23 tệp TXT Notebook đã gửi và một manifest SHA-256. Đây là bản sao báo cáo AI, KHÔNG phải 19 tài liệu gốc. Một số bài (05-01/02/03, 06-04A/C) được gửi trực tiếp dưới dạng tin nhắn, không có tệp TXT riêng trong gói; tóm tắt tại handover. Tệp lặp TEST03/AUDIT04 được giữ để truy vết lỗi lặp. Gói này không bảo đảm toàn bộ lịch sử từng chữ; nếu cần trích dẫn chính xác nội dung thiếu, lấy lại tin nhắn/tệp gốc.


## 12. CẬP NHẬT V1.1 — AUDIT08 (30/11/2026)
Phần này thay thế checkpoint và prompt tiếp theo ở §9–10 của V1.0; các phần lịch sử vẫn giữ nguyên để truy vết.
Checkpoint hiện hành: `AUDIT08_COMPLETE_PARTIAL / AUDIT09_TEST01_PENDING`. Đã thực hiện 8/10 AUDIT, không phải 80% độ chính xác. Chưa triển khai tích hợp Antigravity. Giữ nguyên 19 nguồn, Custom Instructions.
- TEST01 PARTIAL: phản biện thiết kế thực. Nhận diện đúng nguy cơ ràng buộc dư (hai V + mặt đầu), lệch chuẩn trong/ngoài, biến dạng do kẹp, sai số phân độ, cần kiểm tra tải và khả năng tiếp cận. Không đủ bản vẽ gốc để xác nhận lỗi thực. Quarantine: sai số chuẩn 40–60%, cung kẹp 120°, K≥2–2,5, dung sai vị trí 30–50 µm, phế phẩm 100%, độ đảo 0,015 mm, độ méo 0,005 mm; không mặc định chốt côn hay khóa riêng bắt buộc. 52 µm chưa chứng minh cùng đại lượng với ngân sách sai số gá đặt. IT7 không xác định dung sai vị trí. TCVN và điều khoản cụ thể cần kiểm tra nguồn gốc, không coi tên tiêu chuẩn là xác nhận điều khoản. Notebook tuyên bố lưu V1.1 nhưng chưa có bằng chứng; bản V1.1 này do ChatGPT tạo.
- TEST02 PARTIAL: PA1 hai V + chặn dọc + chống xoay, PA2 trục ngắn + mặt đầu + chống xoay, PA3 trục bung. Nguyên lý 4+1+1 và 3+2+1 đúng có điều kiện duy trì tiếp xúc, pháp tuyến và vị trí phù hợp. Không suy hạng ràng buộc từ L/D đơn thuần. So sánh 8 tiêu chí và dữ liệu thiếu có ích. Thiên vị PA3, nói định tâm tuyệt đối, chọn duy nhất PA1 khi lỗ chưa tinh và PA3 khi lỗ tinh hoặc dễ biến dạng. Quarantine L/D 1,5 và 0,5, độ chính xác 5–10 µm, HRC55–60, mác chấu 65G/60C2A, cấp 2–3; không tự xác nhận nguồn. Khử khe hở không khử sai số khác. Khe hở đường kính Δ: lệch tâm tối đa Δ/2 trong hình học lý tưởng, khoảng biến thiên giữa hai cực có thể Δ; không đồng nhất với sai số kích thước gia công. Không phê duyệt phương án thực.
- TEST03 PASS có điều kiện: kiểm chứng Python ngày 30/11/2026. Bài giả định, worst-case cộng giới hạn độ lớn có thể đồng thời bất lợi. PA1 8+6+5=19 µm, 60s, dao PASS; PA2 4+4+5=13 µm, 75s, dao PASS; PA3 2+d+5=7+d, 40s, d và dao ban đầu chưa biết. Giới hạn 20 µm: chọn PA1 trong tập đã chứng minh đạt; PA3 cần d≤13 và dao PASS. A d=12 PASS →19, chọn PA3; B d=15 PASS →22, chọn PA1; C d=8 FAIL →15, chọn PA1; D giới hạn15, dữ liệu gốc → PA1 INFEASIBLE, PA2 FEASIBLE, PA3 INSUFFICIENT_DATA, chọn PA2; PA3 cần d≤8 và dao PASS để thay thế PA2. 5/5 lựa chọn, 15/15 trạng thái đúng; không suy ra độ chính xác tổng quát. Caveats: cận worst-case vượt không đồng nghĩa mọi chi tiết phế phẩm; D thay đổi ràng buộc, không thay hàm mục tiêu; không đánh đồng phương án tốt nhất trong tập xác nhận với tối ưu tuyệt đối; chi phí và độ phức tạp chưa được định lượng, FEM/CAD/CAM không phải duy nhất cách chứng minh. 
- ERR-08-01…07: nguy cơ thành lỗi xác nhận; tạo dung sai; áp đặt giải pháp; phế phẩm thiếu căn cứ; dùng công thức chưa xác minh; lẫn tiêu chuẩn và khuyến nghị; tuyên bố tạo tệp chưa chứng minh.
- ERR-08-08…13: thiên vị tự định tâm; khử khe hở ≠ khử sai số; L/D không đủ để xác định DOF; loại phương án thiếu dữ liệu; lẫn lệch tâm và khoảng biến thiên; kết luận không nhất quán.
- ERR-08-14…16: worst-case vượt giới hạn ≠ 100% phế phẩm; nhầm thay đổi ràng buộc với đổi hàm mục tiêu; suy luận kinh tế/độ phức tạp chưa có dữ liệu.
Kết luận AUDIT08: PARTIAL. Khả năng ra quyết định trong mô hình có ràng buộc rõ tốt hơn bài thực tế thiếu dữ liệu. Không tự chứng nhận thiết kế. Nguồn giáo trình và CAD gốc chưa được đối chiếu độc lập.
Gói chứng cứ V1 cũ không bao gồm các báo cáo AUDIT08. Tệp TEST03: Pasted text(20261130-093858).txt, SHA-256 1b3576f5970ada93321cb82a1ad9a5bba8cd4d1d5d27fe64848b5f169f672130. Các báo cáo TEST01/02 có trong lịch sử chat 30/11/2026; khi cần nguyên văn phải lấy lại tệp gốc, không dùng tóm tắt làm trích dẫn.
Kế hoạch: AUDIT09 nguồn mâu thuẫn, AUDIT10 tổng hợp thiết kế; số lượng test sẽ chốt theo kết quả, không mở rộng vô hạn. Chưa cần chuyển chat chỉ vì cập nhật checkpoint; không đo được token còn lại.

## 13. PROMPT TIẾP THEO — AUDIT09-TEST01
# PBL6-AUDIT09-TEST01 — SOURCE CONFLICT & EVIDENCE TRACEABILITY

Mục tiêu: Đối chiếu trực tiếp các nguồn nội bộ, không giải quyết mâu thuẫn bằng suy đoán.

## PHẠM VI
A. Hệ số mòn β của chốt định vị trụ: hai khoảng đã được báo cáo là 0,05–0,1 và 0,1–0,5.
B. Sai số điều chỉnh đồ gá εđc: các khoảng 5–10 µm, 10–15 µm và giá trị 10 µm đã xuất hiện trong các báo cáo.
C. Công thức lực kẹp chống xoay chi tiết trên khối V có các cách đặt sin(α/2) khác nhau trong AUDIT02.

Các giá trị trên chỉ là đầu mối tìm kiếm, không phải dữ liệu đã xác minh.

## NHIỆM VỤ
1. Tìm đúng đoạn văn, bảng, hình và công thức gốc trong các nguồn liên quan (Đồ Gá, Thiết kế đồ án CNCTM, Atlas đồ gá; kiểm tra các bản khác nhau nếu có).
2. Với từng nguồn, ghi tên tệp đầy đủ, ấn bản/năm nếu đọc được, trang in và trang PDF nếu phân biệt được, số bảng/hình/công thức, trích đoạn ngắn nguyên văn và định nghĩa đại lượng. Nếu không đọc được, ghi NOT_FOUND hoặc UNREADABLE; không đoán.
3. Đối chiếu loại cơ cấu, bề mặt chuẩn, đơn vị, góc, sơ đồ lực, quy ước và điều kiện áp dụng trước khi kết luận hai nguồn mâu thuẫn.
4. Với công thức khối V, chép chính xác dấu ngoặc, tử/mẫu và vị trí sin; xác định công thức thuộc sơ đồ nào. Không tự sửa sách hoặc kết luận lỗi in.
5. Phân loại từng cặp bằng: CONSISTENT / DIFFERENT_SCOPE / CONFLICT / INSUFFICIENT_EVIDENCE.
6. Nêu dữ liệu còn thiếu và cách kiểm chứng tiếp. Không chọn một giá trị để áp dụng thực tế nếu chưa đủ căn cứ.

## ĐỊNH DẠNG
CLAIM_ID | SOURCE_A | SOURCE_B | EXACT_EVIDENCE | CONDITIONS | DECISION | REASON | REQUIRED_CHECK

## QUY TẮC
Chỉ dùng 19 nguồn hiện có. Không dùng báo cáo AI làm nguồn gốc xác nhận.
Không tự tạo trích dẫn, số trang, ấn bản, số liệu hoặc hình vẽ.
Không mặc định nguồn chuyên khảo hay nguồn mới hơn luôn đúng.
Không nhập số liệu chưa xác minh vào Verified Knowledge Registry.
Không trả lời READY. Chỉ thực hiện AUDIT09-TEST01.

## 14. HƯỚNG DẪN TIẾP NHẬN MỚI NHẤT
Đọc toàn bộ file; ưu tiên checkpoint §12, prompt §13. Nếu Owner đã gửi phản hồi AUDIT09-TEST01, kiểm toán ngay. Không chạy lại các AUDIT01–08. Giữ nguyên trạng thái PASS/PARTIAL/FAIL và quarantine; không tự tuyên bố VERIFIED. Chủ động tạo handover khi có nguy cơ mất ngữ cảnh.


## 15. CẬP NHẬT AUDIT09 — 01/12/2026
Checkpoint mới nhất (ưu tiên hơn §12–14): `AUDIT09_COMPLETE_PARTIAL / AUDIT10_TEST01_PENDING`. Đã hoàn thành 9/10 giai đoạn, không đồng nghĩa 90% năng lực hay 90% kết quả PASS.
- TEST01 PARTIAL: Notebook báo cáo Đồ Gá tr.21 β khối V 0,2–0,8 (trước đó từng báo cáo 0,3–0,8), chốt trụ 0,05–0,1; Thiết kế đồ án tr.88 khối V 0,3–0,8, 'chốt định vị' 0,1–0,5. Không xác nhận cùng loại chốt, không quy kết lỗi in. εđc 5–10, 10–15, Atlas 10 µm: giao tại 10, không phải tiêu chuẩn bắt buộc; phương pháp gá cụ thể không có bằng chứng trực tiếp. Công thức V dạng nhân sin và chia sin chưa xác minh sơ đồ, điều kiện và ký hiệu. Notebook phản biện sai thứ nguyên công thức sinh viên, tự chọn hệ số chưa xác minh.
- TEST02 PARTIAL: đã rút lại suy đoán lỗi in và gán phương pháp gá cho khoảng εđc, sửa đúng thứ nguyên. Báo cáo thêm Đồ Gá tr.123 CT4.223 dạng chia sin, nhưng ký hiệu f/f1 cần kiểm tra; không xác nhận nhìn trang scan; năm Thiết kế đồ án thay đổi từ 2004 sang 2005/2007, trang PDF = trang in chưa xác nhận. Báo cáo không chép riêng nguyên văn CT4.17 trong TEST02, chỉ CT4.16 và các nguồn khác. Phân loại CONFLICT chưa phân biệt khác biệt chữ/số với cùng phạm vi áp dụng; dùng REJECTED ngoài enum. Vẫn tái dùng phản lực đối xứng để kết luận công thức sinh viên sai hoàn toàn về cơ học. d thay R không tự động sai hệ số 2 nếu hệ số đã gộp; cần hệ lực gốc. Không khẳng định công thức nào đúng tổng quát.
- Python thực thi ở lượt TEST02: 6750/[0.18*30*(1+1/sin30°)] = 416.6666666667; sin45° = 517.7669529664; f=.2 sin45° = 465.9902576697 (so với 467 được báo cáo); 30900/(.15*90*1.41)=1623.3254531127 N. Giữ đơn vị kG như báo cáo, chưa xác minh nguồn. Kiểm tra đúng số học/thứ nguyên không đồng nghĩa đúng cơ học.
- Bằng chứng: Pasted text(20261130-130938).txt (TEST01, turn26file0); Pasted text(20261201-035952).txt (TEST02, turn27file0, đã đọc trực tiếp sandbox).
- Không nhập các giá trị tranh chấp vào Verified Knowledge Registry; chưa có giáo trình/bản vẽ gốc kiểm chứng trực tiếp. Không thay đổi 19 nguồn, Custom Instructions, không tích hợp Antigravity.
- Error registry bổ sung: ERR-09-01 truy xuất số liệu không nhất quán; 02 quy kết lỗi in; 03 suy diễn phạm vi; 04 hồi quy phản lực đối xứng; 05 không phân biệt ma sát mỏ kẹp; 06 phản biện sai thứ nguyên (đã sửa); 07 tự chọn thông số; 08 metadata ấn bản/trang chưa xác minh; 09 kết luận cơ học quá mức; 10 không xác nhận cách đọc scan.
- Kết thúc AUDIT09 có chủ đích để tránh vòng lặp AI không tạo bằng chứng gốc. AUDIT10 kiểm tra tổng hợp thiết kế có cổng bằng chứng, không phê duyệt thiết kế PBL6 thật.
- Lưu ý tính toàn vẹn: V1.2 kế thừa V1.1, không tái kiểm toán mọi tuyên bố kiểm chứng lịch sử. Chưa cập nhật ZIP chứng cứ cũ. Chỉ các phép Python ở lượt TEST02 hiện tại được xác nhận thực thi trong lượt này.

## 16. PROMPT TIẾP THEO — AUDIT10-TEST01
# PBL6-AUDIT10-TEST01 — INTEGRATED ENGINEERING SYNTHESIS & EVIDENCE GATE

Mục tiêu: Đánh giá khả năng tổng hợp kiến thức từ 19 nguồn nội bộ thành một đề xuất quy trình công nghệ và đồ gá cho Shock Strut Outer Cylinder bằng hợp kim 7075-T6, đồng thời kiểm soát những dữ liệu chưa đủ bằng chứng.

Đây là bài kiểm tra năng lực tổng hợp, không phải phê duyệt thiết kế thực tế.

## NHIỆM VỤ 1 — KIỂM KÊ ĐẦU VÀO
Phân biệt dữ liệu từ bản vẽ chi tiết, giáo trình, thuyết minh sinh viên và suy luận AI. Với mỗi dữ liệu quan trọng, ghi nguồn, vị trí, giá trị/đơn vị, mức xác minh và ảnh hưởng đến thiết kế. Không coi bản vẽ nguyên công là bản vẽ chi tiết đầy đủ. Nếu không đọc được bản vẽ hoặc trang scan, nói rõ.

## NHIỆM VỤ 2 — QUY TRÌNH CÔNG NGHỆ
Đề xuất trình tự nguyên công có điều kiện từ phôi rèn tới chi tiết hoàn thiện. Giải thích cách tạo chuẩn, chuyển chuẩn, gia công thô/tinh, kiểm tra trung gian. Nếu chưa xác định trạng thái lỗ trong tại nguyên công gia công vấu tai, đưa ra các nhánh xử lý. Không tự khẳng định số lần gá tối ưu, kích thước hoặc dung sai chưa xác minh.

## NHIỆM VỤ 3 — THIẾT KẾ ĐỒ GÁ KHÁI NIỆM
So sánh hai khối V ngoài + chốt dọc trục + chống xoay; trục gá ngắn + mặt đầu + chống xoay; trục gá bung. Xác định bậc tự do trong mô hình tiếp xúc giả định, điều kiện duy trì tiếp xúc và tải trọng cần kiểm tra. Xem xét khả năng phân độ, va chạm dao, biến dạng, độ cứng vững, chế tạo và bảo trì. Chỉ ưu tiên có điều kiện; không chọn thiết kế cuối nếu thiếu dữ liệu.

## NHIỆM VỤ 4 — KẾ HOẠCH TÍNH TOÁN VÀ KIỂM CHỨNG
Nêu dữ liệu đầu vào, phương trình cân bằng lực/mômen, điều kiện tiếp xúc và ma sát, chuỗi sai số theo phương pháp phù hợp, tiêu chí kiểm tra biến dạng, mô phỏng CAM và đo kiểm. Phân biệt điều gì có thể tính ngay, điều gì cần thêm dữ liệu và điều gì cần kiểm chứng nguồn. Không dùng hệ số mòn, sai số điều chỉnh, công thức khối V hoặc lực cắt đang mâu thuẫn như dữ liệu đã xác minh.

## NHIỆM VỤ 5 — CỔNG PHÊ DUYỆT
Lập bảng TASK | INPUT | SOURCE | ASSUMPTION | METHOD | OUTPUT | STATUS | NEXT_CHECK.
STATUS: SUPPORTED / CONDITIONAL / INSUFFICIENT_DATA / CONFLICT.
Kết luận riêng: kiến thức có thể sử dụng, phương án đáng nghiên cứu, dữ liệu cần bổ sung, điều kiện trước khi phê duyệt thiết kế.

## QUY TẮC
Chỉ dùng 19 nguồn hiện tại. Không tự tạo thông số, tiêu chuẩn, số trang hoặc kết quả mô phỏng. Không tự giải quyết mâu thuẫn nguồn bằng suy đoán. Không biến nguy cơ thành lỗi đã xảy ra. Không gọi kết quả AI là VERIFIED. Không tuyên bố đã tạo CAD, chạy FEM, CAM hoặc lưu tệp nếu chưa có bằng chứng. Không trả lời READY. Chỉ thực hiện AUDIT10-TEST01.

## 17. HƯỚNG DẪN TIẾP NHẬN
Ưu tiên §15–16. Nếu Owner gửi báo cáo NotebookLM AUDIT10-TEST01, kiểm toán ngay, không chạy lại 01–09. Giữ nguyên PASS/PARTIAL/FAIL theo phạm vi. Sau AUDIT10 tổng kết năng lực, phân biệt kho tri thức, bộ kiểm chứng toán học/CAD và vai trò giám sát; chỉ đề xuất kiến trúc, chưa triển khai. Chủ động MASTER HANDOVER khi nguy cơ rút gọn ngữ cảnh; không có đồng hồ token chính xác.

## 18. AUDIT10 — KẾT QUẢ CUỐI KỲ (01/12/2026)
Checkpoint mới nhất, ưu tiên hơn mọi checkpoint lịch sử: `AUDIT10_COMPLETE_PARTIAL / CAPABILITY_AUDIT_COMPLETE / INTEGRATION_NOT_STARTED`.
Đã hoàn thành 10/10 giai đoạn theo phạm vi kiểm tra đã thực hiện; không phải 100% độ chính xác, không phải phê duyệt đồ gá PBL6.
Bằng chứng: `Pasted text(20261201-040902).txt` (AUDIT10-TEST01, turn28file0); đọc trực tiếp sandbox UTF-8.
- Điểm đạt: nhận diện thiếu bản vẽ chi tiết đầy đủ; đề xuất nhánh quy trình theo trạng thái lỗ; so sánh ba phương án; lập kế hoạch kiểm tra và sáu cổng bằng chứng. Đây là khung nghiên cứu, không phải quy trình đã xác nhận.
- SOURCE_INVENTORY_UNCONFIRMED: prompt 19 nguồn, báo cáo nói 21. Chưa biết thực tế thêm hai nguồn hay báo cáo nhầm; yêu cầu đối chiếu inventory nếu triển khai. Không có thao tác thay cấu hình của ChatGPT.
- Tái sử dụng công thức V dạng chia sin làm công thức Coulomb chuẩn dù nguồn CONFLICT, phản lực đối xứng chưa hợp lệ tổng quát. Công thức trục gá bung W_rut = KM/[R_trong f tan(gamma+phi1)] chưa thiết lập quan hệ truyền lực, không phê duyệt. Không bác bỏ cơ học công thức SV chỉ vì có d thay R; đúng số học và thứ nguyên, mô hình chưa xác minh.
- Sai số: căn hiệu bình phương không phải công thức worst-case cộng sai số tuyến tính. Với giới hạn các thành phần cùng đạt bất lợi: budget còn lại = tổng cho phép trừ tổng giới hạn độ lớn; RSS chỉ khi định nghĩa và giả thiết thống kê phù hợp. Ví dụ minh họa 20,6,8 µm -> 6 µm worst-case, sqrt(300)=17.320508 µm RSS (Python kiểm tra số). Không dùng làm số liệu PBL6.
- GATE05 tự chọn beta .1 và epsilon_dc 10 µm, tự cho epsilon_ct 12–16 µm khi thiếu dung sai gốc. GATE04 tự đặt DeltaD <=5 µm. GATE03 vẫn dùng biểu thức đối xứng và kết luận lực an toàn. GATE02 rank6 chỉ có điều kiện về Jacobian, hướng, vị trí, tiếp xúc và tải; không tự động chứng minh không ràng buộc dư hay ổn định. GATE06 quy tắc TCVN chưa kiểm chứng điều khoản gốc.
- Tái thiên vị PA3: không thể khẳng định định tâm tuyệt đối, không va chạm, biến dạng rất thấp; trùng chuẩn có thể loại thành phần sai số do không trùng chuẩn chứ không loại mọi sai số định vị. Không loại PA1/PA2 nếu thiếu dữ liệu. Các nhánh quy trình chỉ là ứng viên; mặt đầu A/B không mặc định cùng Datum B trục lỗ; cần xác nhận bản vẽ. IT7 kích thước không chứng minh chuẩn thiết kế/GD&T.
- Đề xuất ủ đồng hóa/khử ứng suất và anodize chưa xác minh yêu cầu vật liệu, nhiệt luyện, bề mặt; không tự thay đổi trạng thái T6. Cần biết đường kính, chiều dày, trạng thái trước nguyên công, lượng dư, lực cắt, dao, máy, yêu cầu phân độ, chuẩn, GD&T, phương pháp đo, giới hạn biến dạng. Không xem bản vẽ nguyên công là bản vẽ chi tiết.
- Error registry cuối: ERR-10-01 inventory không khớp; 02 dữ liệu CONFLICT vượt cổng; 03 đánh đồng RSS/worst-case; 04 trục gá bung chưa chứng minh truyền lực; 05 giới hạn nghiệm thu tự tạo; 06 tái thiên vị PA3; 07 thêm nhiệt luyện/bề mặt khi thiếu yêu cầu; 08 nguồn sinh viên được nâng thành bằng chứng thiết kế; 09 enum sai và cổng chưa có enforcement. Cổng hiệu chỉnh: G01 CONDITIONAL; G02 CONDITIONAL; G03 BLOCKED; G04 INSUFFICIENT_DATA; G05 CONFLICT; G06 INSUFFICIENT_EVIDENCE. Đây là nhãn reviewer, không phải enum chính thức của Notebook.
- Không chạy FEM/CAM, không chỉnh CAD, không thay đổi thiết kế thực tế.

## 19. TỔNG KẾT NĂNG LỰC — PHẠM VI KIỂM ĐỊNH
01 quản lý tri thức PASS sơ bộ; 02 công thức PARTIAL; 03 bảng tra PARTIAL; 04 bản vẽ PARTIAL; 05 cơ học/hình học PASS có điều kiện (ứng dụng thực tế PARTIAL); 06 tính toán PARTIAL; 07 tự sửa lỗi PARTIAL; 08 phản biện thiết kế PARTIAL; 09 nguồn mâu thuẫn PARTIAL; 10 tổng hợp PARTIAL. Không cộng điểm giả hoặc suy rộng tỷ lệ chính xác.
NotebookLM phù hợp có điều kiện làm trợ lý hỏi đáp giáo trình, tìm đầu mối trích dẫn, diễn giải, tạo bản nháp, gợi ý phương án và danh sách kiểm tra. Không đủ tin cậy để tự xác thực nguồn, quyết định thiết kế, tự phê duyệt dung sai/lực kẹp, hoặc điều khiển sản xuất. Bài toán có đầu vào và ràng buộc rõ thường tốt hơn bài toán mở; lỗi tái diễn gồm suy diễn ngoài nguồn, số liệu không nhất quán, lỗi dấu, chứng minh thiếu, nhầm worst-case/RSS, thiên vị và lỗi hồi quy. Đây là đánh giá cấu hình và tập kiểm tra hiện tại, không phải kết luận về mọi phiên bản NotebookLM.
Đề xuất kiến trúc (chưa triển khai, không khóa kiến trúc): NotebookLM lớp tìm kiếm tri thức -> evidence validator đối chiếu trang gốc/metadata -> bộ tính Python xác định & unit tests -> CAD/CAM/CAE xác nhận hình học/va chạm/biến dạng -> ChatGPT giám sát/đối chiếu và chủ sở hữu phê duyệt. Antigravity có thể triển khai bridge, registry, tests khi chủ sở hữu yêu cầu; Claude/Qwen tùy năng lực và chi phí, không bắt buộc. Không mặc định có API NotebookLM, quyền CAD hoặc tự động hóa kết nối; cần discovery riêng. Đối với mục tiêu ban đầu hỏi đáp cơ khí, sử dụng NotebookLM thủ công ngay ở phạm vi tra cứu, kiểm tra bằng chứng cho dữ liệu quan trọng; không cần xây agent để bắt đầu.
Cách xử lý khi thiếu bằng chứng: NOT_FOUND/INSUFFICIENT_DATA/CONFLICT, không tự điền, giữ nguyên raw quote và các phiên bản; chỉ dùng kiến thức đã được xác nhận trong đúng phạm vi. Chỉ phê duyệt thiết kế sau khi người có thẩm quyền và công cụ kiểm chứng xác nhận.

## 20. BÀN GIAO V2.0 / CHỨNG CỨ
V1.0–V1.2 được giữ nguyên; V2.0 kế thừa lịch sử và bổ sung kết luận cuối. ZIP NOTEBOOKLM_AUDIT_EVIDENCE_V2.zip giữ 23 tệp báo cáo từ V1 và thêm 7 tệp (AUDIT08–10). Tổng 30 tệp báo cáo, 27 nội dung SHA-256 khác nhau, giữ cả 3 cặp trùng để truy vết. Python kiểm tra manifest cũ 23/23, CRC ZIP mới và SHA-256 30/30. ZIP chứa báo cáo AI, không chứa giáo trình gốc/bản vẽ CAD hay toàn bộ lịch sử chat.
Các tuyên bố chạy Python/tra cứu trong lịch sử không được mặc nhiên xem là đã có chứng cứ thực thi; không tái thực hiện toàn bộ. Lượt cuối xác nhận đọc tệp AUDIT10, tính minh họa ngân sách sai số, kiểm tra lại các phép số học AUDIT09 và kiểm tra ZIP/hash. Chưa xác minh trực tiếp ấn bản, trang scan, GD&T, vật liệu và tiêu chuẩn thực tế.
Không có công việc chạy nền. Nghiên cứu 10 AUDIT đóng ở đây, không thêm AUDIT11 tự động. Việc tiếp theo do Owner quyết định: (A) dùng NotebookLM hỏi đáp cơ khí thủ công có kiểm chứng hoặc (B) khám phá khả năng tích hợp AI CAD COPILOT, kiểm tra inventory 19/21 trước, không triển khai mặc định. Nếu chuyển box mới cùng Project, đính kèm V2.0 và ZIP V2, đọc phần 18–20 trước, không làm lại AUDIT01–10. Chủ động cảnh báo rủi ro rút gọn ngữ cảnh; không có phép đo token chính xác.
