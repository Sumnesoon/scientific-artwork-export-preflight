# 好任务

面向“科研绘图·规范导出与文件检查”：输入技术要求 JSON 与 `make_figure()` 脚本，导出指定 `file_name` 的 TIFF/PDF/EPS，并重开文件生成 `preflight.json`（逐项 `metric/required/measured/pass` 与 `all_pass/failures/limitations`）和 `result.json`。

适用科研投稿前体检；用于捕获“预览正常但导出不合规”：`bbox_inches='tight'` 改物理尺寸、默认 Type 3 字体、TIFF 颜色/压缩/体积不合规、文字越界/碰撞/缺字、位图降采样/旋转及报告不读文件。不处理分析/重画、不宣称外部软件兼容、不把改 DPI/插值/未执行检查写成通过。

# 好作品

提交 `SKILL.md`（入口 SOP，含 YAML frontmatter）与 `export_artwork.py`；调用：`python export_artwork.py <requirements.json> <make_figure.py> <output_dir>`。脚本在无界面 Agg 调用 `make_figure()`，固定物理尺寸（禁 tight bbox）、设 `pdf.fonttype=42`/`ps.fonttype=42`、提升最小线宽/字号、等比缩放 `s=min(1,sx,sy)`（不拉伸轴）并检测跨轴碰撞；长标签不可容纳时保留 clip 并如实失败。

导出实测：TIFF 读元数据/DPI/颜色/压缩/透明度/像素/字节；PDF 用 PyMuPDF 测页面盒、字体/Type 3、矢量路径、线宽/字号、文本、颜色通道、透明及位图原生像素/ppi/方向（pypdf 降级）；EPS 解析 header，有 Ghostscript 转 PDF 实测，否则 companion/header 并标 `WARN`/`limitations`。PDF/companion PDF 由 `page.get_text("dict")` span bbox 计算 `label_overlap`（交叠/较小 bbox >0.15 判 FAIL，过滤同行/纯符号），输出冲突对/bbox/remediation。

每项 check 含 `metric/required/measured/pass/status/root_cause/remediation`，顶层有 `status_summary/remediations/remediation_attempts`；`result.json` 同步 `all_pass/status/limitations` 等字段，`output_contract` 按输入填充、无输入 `{}`。有界修复仅对未指定压缩且超限 TIFF 换无损压缩重导重测 1 次并记录，不放宽阈值；未知字段以 `unmapped_*` FAIL；不硬编码文件名/尺寸。

# 好效果

**功能与异常（本地实测）**
- 核心 5 例+B 4 例全过；重叠标注 fixture 仅 `label_overlap` FAIL（ratio=1.0，含冲突对/remediation）；长 y 标签图 `scale_x=scale_y=0.950793`、`aspect_ratio_change=1.0`、`artist_clip=[]`；TIFF 自动修复 LZW→Deflate（1,104,022→651,268 B），审计 18/18、`overall_pass=true`。
- B 4 例全过：multipanel 24/24、gray_zip 18/18（600 dpi 灰度 Deflate）、eps_colorbar 15/15、crowded_longlabel 25/25（110×75 mm、长标签/图例/含空格名；不改脚本，缩放 0.8146、碰撞 7→0、max ratio 0.0664）。
- C 红队 17/17 拦截、零未捕获 Traceback（伪造/空 PDF、坏 JSON、缺参/脚本及 export 异常）；两次摘要哈希一致。8 例重复两次：检查/报告全等，TIFF 字节一致，PDF/EPS 指标一致（字节因字体子集/ID 不同）。

**A-without vs A-with（冻结 5 例，含组合硬例，统一 `lab/audit.py` 独立审计）**

| 运行 | 技术项 | 必需项 | 合规 | 缺陷 | 检出率 | 假all_pass | 返工 |
|---|---:|---:|---:|---:|---:|---:|---:|
| without/run1 | 74.65% (53/71) | 83.78% (93/111) | 0/5 | 18 | 5.56% | 4/5 | 5/5 |
| without/run2 | 70.42% (50/71) | 81.08% (90/111) | 0/5 | 21 | 42.86% | 1/5 | 5/5 |
| with/run1 | 100% (71/71) | 100% (111/111) | 5/5 | 0 | 无缺陷 | 0/5 | 0/5 |
| with/run2 | 100% (71/71) | 100% (111/111) | 5/5 | 0 | 无缺陷 | 0/5 | 0/5 |

独立 PDF 碰撞探针：without 两组 3/3 PDF 例分别 19 对（max 0.6849）与 8 对（max 0.3165），0/3 报告 `label_overlap`；with 两组均 0 对且 3/3 报告通过。组合硬例含尺寸偏差（10×7.2 in vs 95×68 mm）、默认 Type 3、透明 PDF 与拥挤标签/页脚：without 均失败，with 均通过。

**方法学边界与限制**：A-without 为仅依同一提示在干净工作区独立编写、不加载 Skill/脚本的两份实现；A-with 为按 `SKILL.md` 在新鲜工作区执行提交脚本的两次独立流程。输入哈希/解释器一致并审计；本环境无独立同模型 LLM API，A-with 两组为流程执行而非独立模型采样；`lab/stability` 仅为稳定性复测。四组重试/人工介入均 0；A-without 冻结前修过 `IFDRational` 序列化缺陷，正式日志仅记修正后。限制：无 GS 时 EPS 用 companion/header 并标 `WARN`；TIFF 字体/线宽/碰撞依赖 companion layout；非 RGB/RGBA 矢量不自动转换并标 `WARN`；新字段如实 FAIL；包内无二进制/预制结果/凭证。
