# Scientific Artwork Export Preflight

Agentic Science Playground · S06 科研绘图 · 规范导出与文件检查 · `challenge-aa714625`

[Skill 入口](SKILL.md) · [设计说明与验证边界](SUBMISSION.md) · [导出与预检脚本](export_artwork.py) · [验证证据](evidence/)

根据 `requirements.json` 与 `make_figure.py` 导出指定 `file_name` 的 TIFF / PDF / EPS，重新打开实际落盘文件测量格式、物理尺寸、有效 DPI、颜色模式、压缩方式、字体嵌入与 Type 3 字体、矢量路径、线宽、字号、文字越界与碰撞、透明通道以及内嵌位图像素/ppi/方向，并输出结构化 `preflight.json` 与 `result.json`。

## 安装

使用 Python 3.11+，建议在虚拟环境中安装依赖：

```bash
python -m pip install -r requirements.txt
python -c "import matplotlib, numpy, PIL, fitz"
```

缺少 PyMuPDF 时脚本会降级到 `pypdf` 并在报告中标注限制；EPS 在无 Ghostscript 时使用 companion PDF/header 测量并如实写入 `WARN` / `limitations`。

## 使用

```bash
python export_artwork.py <requirements.json> <make_figure.py> <output_dir>
```

复检已有产物：

```bash
python export_artwork.py <requirements.json> <make_figure.py> <output_dir> --inspect-only <file>
```

输出：`<output_dir>/<file_name>`、`preflight.json`、`result.json`。`preflight.json` 中每项 check 含 `metric/required/measured/pass/status/root_cause/remediation`，顶层含 `all_pass/failures/limitations/remediations/remediation_attempts/status_summary`；`result.json` 与 preflight 的关键状态字段同步，`output_contract` 按输入填充、无输入时为 `{}`。

## 实测摘要（本地自测）

- Wave 4 全量回归门禁：`all_ok=true`；核心 5 例 + B 泛化 4 例独立审计全部 `all_pass=true`；C 红队 17/17 拦截、0 未捕获 Traceback；8 例重复两次检查与报告全等，TIFF 字节一致；含空格干净目录按文档命令通过；`s06_*` 临时目录新增 0。
- A-without vs A-with（冻结 5 例，统一独立审计）：A-without 两组技术项通过率 74.65% / 70.42%、必需项 83.78% / 81.08%、技术合规 0/5、虚假 `all_pass` 4/5 与 1/5；A-with 两组技术项与必需项均 100%、技术合规 5/5、虚假 `all_pass` 0/5。
- 具体证据见 [`evidence/`](evidence/)，方法与限制说明见 [`SUBMISSION.md`](SUBMISSION.md)。

## 能力边界

不重新设计科研内容或新增数据分析；不宣称未实际运行的外部软件兼容性；不把修改 DPI 标签或插值放大表述为恢复原生高分辨率细节；隐藏配置中未识别字段会以 `unmapped_*` 如实失败。
