---
name: scientific-artwork-export-preflight
description: 按 JSON 要求导出 matplotlib make_figure() 为 TIFF/PDF/EPS，重开实测并生成 preflight.json/result.json，含字体/尺寸/碰撞/透明度检查与有界修复。
---

# 科研绘图：规范导出与文件检查
**适用**：已有 `make_figure()` 脚本和技术要求 JSON，导出指定 `file_name` 的 TIFF/PDF/EPS 并交付实测报告；不重画图/新分析/虚构兼容性或通过项。

## 输入、依赖与调用
输入：`requirements.json`（兼容扁平/嵌套：`width_mm`、`dimensions`、`fonts`、`camera_insert`、`export`）和 `make_figure.py`；同目录或 `/input/case.json` 可提供 `case_id`/`output_contract`。
依赖自检（失败：缺 PyMuPDF 时 PDF 降级 pypdf 并标 `WARN`；EPS 无 GS 用 companion/header 并记入 `limitations`）：
```bash
python -c "import matplotlib, numpy, PIL, fitz"
```
```bash
python export_artwork.py <requirements.json> <make_figure.py> <output_dir>
```
复检：`--inspect-only <文件>`（仍传 requirements/script）。
输出：`file_name`；`preflight.json` 的 `checks[]` 含 `metric/required/measured/pass/status/root_cause/remediation`，顶层含 `all_pass`（全部 `checks[].pass` 合取）、`failures/limitations/remediations/remediation_attempts/status_summary/measurement_basis/warnings/errors/observations`；`result.json` 含 `case_id/status/all_pass/artwork/preflight/files/outputs/checks_passed/checks_total/elapsed_s` 及同步自 preflight 的 `limitations/remediations/remediation_attempts/status_summary/warnings/errors`，`status`: `success/partial/failed`，`output_contract` 无输入为 `{}`。

## 标准流程（SOP）
1. 确认输入存在且 `make_figure()` 可在 Agg 无界面运行；不改脚本。
2. 运行命令：固定物理尺寸（禁 `bbox_inches='tight'`）、设 `pdf.fonttype=42`/`ps.fonttype=42`、提升最小线宽/字号、固定画布内等比适配/检测碰撞，按配置写 TIFF 颜色/压缩/DPI、保留内嵌位图原生像素/方向，再重开落盘文件实测。
3. 按退出码处置：`exit=0, all_pass=true` 核对产物/报告后交付；`exit=0, all_pass=false` 查 `failures/limitations/remediation_attempts/observations` 并修输入重跑，不得手改通过；`exit=2` 查 stderr 与 `completed_inspection`，修依赖、坏 JSON 或损坏输入。
4. 视觉完整性检查：渲染图稿预览（PDF 用 PyMuPDF 渲染、TIFF 直接打开、EPS 用 companion PDF/渲染器），查缺字、裁切及标签/图例/坐标轴遮挡重叠，并核对 `label_clearance`、`layout_text_bounds`/`artist_clip`、`label_overlap`（>0.15 判 FAIL，列冲突对/坐标）、`missing_glyphs`；无法安全修复时如实 FAIL 并按 remediation 调整。

## 失败分支
- 缺字/字体：按 `missing_glyphs`/`font_family` 换覆盖字体或字符，不删检查项。
- 尺寸/线宽/字号：核对单位；已提升线宽/字号并等比适配，仍失败则查硬约束或缩短标签，禁非等比拉伸。
- TIFF：核对 `color_mode`(L/RGB/RGBA/CMYK/1)、`compression`(lzw/deflate/raw/packbits) 与 `max_file_bytes`/`max_file_size_mb`；仅未指定压缩且超限时自动换无损压缩重导最多 1 次并记录，不放宽阈值。
- 矢量/字体冲突：TIFF 为光栅样本，要求矢量/实时字体时 `live_objects` FAIL，改 PDF/EPS 或确认边界。
- 透明：EPS 无实时 alpha，`transparent=true` 如实 FAIL；PDF 按角点/透明比例判定。
- 内嵌位图：`camera_*` 重解 PDF 图像核对原生像素/有效 ppi/方向；不足时缩小放置或换高分辨率源图，禁插值。
- 测量边界：TIFF 线宽/字号/碰撞依 companion layout；EPS 无 Ghostscript 依 companion/header；PDF/EPS 非 RGB/RGBA 记 `color_space_conversion_boundary` WARN；未知字段以 `unmapped_requirement:*`/`unmapped_metric:*` FAIL，扩展测量后再跑。

## 完成定义
- [ ] 目标 `file_name` 为新导出且可重开。
- [ ] `preflight.json` 各项来自真实文件实测；`all_pass` 为全部 `checks[].pass` 合取；非 PASS 项均有 `root_cause`/`remediation`。
- [ ] 硬指标全过，否则 `status=partial` 如实列失败/限制；`result.json` 的 `all_pass/status/limitations/remediations/remediation_attempts/status_summary` 与 preflight 一致。
- [ ] 已做预览与碰撞/裁切核对；未写入账号、密码、Token 或 API Key。
