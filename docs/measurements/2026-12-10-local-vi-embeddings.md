# Model nhúng tiếng Việt chạy trên máy, so với Qwen3, 2026-12-10

## Vì sao đo

Hai bài so sánh model nhúng cho tiếng Việt (Bizfly Techblog, đăng lại trên Viblo, 2025) xếp hạng PhoBERT, ViEmbedding, bge-vi-base và sBERT-Vi trên STS-Vi và UIT-ViQuAD.
Hai bài không nêu cách đo chi tiết và không có Gemini Embedding, BGE-M3, e5 hay Qwen3.
Câu hỏi: trên chính tài liệu môn học của dự án, có model nào chạy miễn phí trên CPU tìm đoạn tốt hơn model đang dùng không.

## Cách đo

- Không tốn tiền: mọi model chạy trên CPU của máy cá nhân; đọc tài liệu trong image backend với mạng tắt (`--network none`), tắt bước sửa công thức bằng ảnh (`FORMULA_VISION_MODEL=`).
- Tài liệu: bản có trên máy của 4 môn (Lập trình nâng cao 3/5 tệp, Giải tích 1, Hệ điều hành, CNXH khoa học), cắt bằng code của lần đo `2026-11-12-chunking-remeasure.md` (commit `9c80c3d`) để khớp đúng đoạn đáp án qua mã băm. Được 364 đoạn.
- Câu hỏi: 137 câu của bộ 250 câu (`chunking/truy_van.json`) có đoạn đáp án khớp. Bỏ môn Học máy (bản ghi âm không có trên máy) và 8 câu có đoạn đổi chữ vì không sửa công thức.
- Tìm trong phạm vi một môn như chat. Dense: cosine. Hybrid: dense 30 + BM25 30 (cùng cách tách từ `\w+`), gộp RRF k = 60, như `app.retrieval.search`. Không có bước Jev.
- Model nào có hướng dẫn tiền tố thì dùng đúng tiền tố đó (e5: `query: `/`passage: `; Qwen3 có thêm một dòng dùng prompt `query`). PhoBERT nhận tối đa 256 token, tách từ bằng pyvi theo hướng dẫn của model.
- Script: `2026-12-10-local-vi-embeddings/export_chunks.py` (cắt và khớp đáp án), `bench.py` (nhúng và chấm); kết quả đầy đủ, cả thứ hạng từng câu, trong `ket_qua.json`.

## Kết quả

| Model | Dense R@1 | Dense R@8 | Dense MRR@10 | Hybrid R@1 | Hybrid R@8 | Hybrid MRR@10 | Nhúng 364 đoạn |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3-Embedding-0.6B (mốc) | 0,730 | 0,971 | 0,824 | 0,788 | 0,993 | 0,869 | 331 s |
| Qwen3-Embedding-0.6B + prompt | 0,737 | 0,993 | 0,834 | 0,818 | 0,993 | 0,887 | 329 s |
| BAAI/bge-m3 | 0,723 | 0,985 | 0,822 | 0,766 | 0,985 | 0,859 | 195 s |
| AITeamVN/Vietnamese_Embedding | 0,781 | 0,985 | 0,860 | 0,803 | 0,993 | 0,876 | 193 s |
| intfloat/multilingual-e5-base | 0,715 | 0,964 | 0,813 | 0,796 | 0,978 | 0,872 | 65 s |
| bkai-foundation-models/vietnamese-bi-encoder | 0,438 | 0,737 | 0,536 | 0,569 | 0,912 | 0,696 | 44 s |
| dangvantuan/vietnamese-embedding | 0,358 | 0,745 | 0,504 | 0,540 | 0,898 | 0,679 | 45 s |
| keepitreal/vietnamese-sbert | 0,365 | 0,686 | 0,455 | 0,562 | 0,854 | 0,671 | 46 s |

So với Qwen3 ở Recall@1 (câu đúng thêm, câu mất, McNemar p):

| Model | Dense | Hybrid |
| --- | --- | --- |
| Qwen3 + prompt | 6, 5, p = 1 | 6, 2, p = 0,29 |
| bge-m3 | 17, 18, p = 1 | 11, 14, p = 0,69 |
| AITeamVN | 20, 13, p = 0,30 | 12, 10, p = 0,83 |
| multilingual-e5-base | 18, 20, p = 0,87 | 15, 14, p = 1 |
| ba model PhoBERT | mất 51 đến 57 câu, p < 0,001 | mất 39 đến 41 câu, p < 0,001 |

MRR@10 dense theo môn:

| Model | Lập trình NC | Giải tích 1 | Hệ điều hành | CNXH khoa học |
| --- | ---: | ---: | ---: | ---: |
| Qwen3 | 0,839 | 0,893 | 0,721 | 0,856 |
| AITeamVN | 0,882 | 0,824 | 0,832 | 0,884 |
| bge-m3 | 0,805 | 0,729 | 0,799 | 0,891 |
| bkai bi-encoder | 0,524 | 0,419 | 0,344 | 0,732 |

- Ba model dựa trên PhoBERT, nhóm được hai bài xếp cao, kém hẳn ở cả bốn môn. Ít chênh nhất ở CNXH khoa học (văn xuôi tiếng Việt), chênh nhiều nhất ở Giải tích (nhiều công thức) và ở Hệ điều hành, Lập trình nâng cao (slide tiếng Anh; câu hỏi Hệ điều hành toàn tiếng Anh, Lập trình nâng cao 23/29 câu tiếng Anh). Một phần vì chúng chỉ đọc 256 token: 55/364 đoạn dài quá 180 từ bị cắt bớt.
- AITeamVN (bge-m3 tinh chỉnh cho tiếng Việt) cao nhất ở dense, nhưng hơn Qwen3 không đủ chắc (p = 0,30). Khi có BM25 thì mọi model đa ngôn ngữ chỉ cách nhau trong khoảng nhiễu.
- Không đo Gemini Embedding (tốn tiền). Lần đo `2026-11-22-gemini-embedding.md` cho Gemini và Qwen3 ngang nhau trong khoảng 0,004 khi có hybrid + Jev, nên mốc Qwen3 ở đây đại diện được cho model đang dùng.

## Giới hạn

- 137 câu, 4 môn, không có Học máy; tài liệu Lập trình nâng cao thiếu 2 tệp nên mỗi câu có ít đoạn nhiễu hơn bộ đầy đủ. Số tuyệt đối vì vậy không so trực tiếp với các lần đo trước, chỉ so giữa các model trong bảng này.
- Không có bước Jev; hệ thống thật xếp lại bằng Jev, và lần đo 22/11 cho thấy Jev còn thu hẹp chênh lệch giữa các model nhúng.
- Đoạn PDF đọc không sửa công thức, nên Giải tích khác bản hệ thống thật đọc.

## Quyết định

Giữ Gemini Embedding. Không model chạy trên máy nào hơn mốc một cách chắc chắn, còn nhóm model tiếng Việt trong hai bài kém rõ trên tài liệu của dự án.
Nếu sau này cần thay Qwen3 ở profile `local-embedder` (nơi không được gửi tài liệu ra ngoài), AITeamVN/Vietnamese_Embedding là ứng viên đáng thử: dense nhỉnh hơn và nhúng nhanh hơn trên CPU. Nhưng nó ra vector 1.024 chiều, phải đổi cột vector (đang 768) và nhúng lại toàn bộ.

Chạy lại:

```bash
export BENCH_DIR=/một/thư/mục/tạm   # chứa văn bản tài liệu và vector, không đưa vào kho mã
mkdir -p "$BENCH_DIR/old" && git archive 9c80c3d backend | tar -x -C "$BENCH_DIR/old"
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp --entrypoint "" \
  -e PYTHONPATH=/src -e FORMULA_VISION_MODEL= -e SECRET_KEY=x -e DATABASE_URL=postgresql+psycopg://x:x@localhost:1/x \
  -v "$BENCH_DIR/old/backend":/src:ro -v "$PWD/docs/documents":/docs:ro -v "$PWD/docs/measurements/chunking":/q:ro \
  -v "$PWD/docs/measurements/2026-12-10-local-vi-embeddings":/s:ro -v "$BENCH_DIR":/out -w /src \
  do-an-backend /app/.venv/bin/python /s/export_chunks.py /docs /q/truy_van.json /out/corpus_old.json
python -I docs/measurements/2026-12-10-local-vi-embeddings/bench.py   # cần torch CPU, sentence-transformers, sentencepiece, rank_bm25, pyvi
```
