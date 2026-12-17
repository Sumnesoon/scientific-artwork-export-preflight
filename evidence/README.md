# Evidence

本目录保存 `challenge-aa714625`（S06 科研绘图·规范导出与文件检查）本地验证的 JSON/Markdown 摘要；完整脚本与测试材料保留在本地 `lab/` 中。所有数值来自实际运行，未作人工改写。

- `wave4_regression_summary.json`：Wave 4 全量回归门禁（core / B / C / 重复稳定性 / 含空格干净目录 / 临时目录残留）。
- `b_independent_audit_summary.json`：B 跨场景 4 例统一独立审计摘要。
- `c_redteam_audit.json` 与 `c_redteam_hash_check.json`：C 红队 17 例审计结果与两次运行摘要一致性校验。
- `stability_summary.json`：8 例重复两次稳定性摘要（检查/报告/TIFF 字节一致性）。
- `ab_summary.json` 与 `ab_summary.md`：A-without vs A-with 冻结 5 例对照与独立 PDF 碰撞探针汇总。

方法学边界：A-without 为两个独立 clean-room 实现；A-with 为按最终提交快照在新鲜工作区执行的两组流程运行。当前环境为单模型实例、无独立同模型 LLM API，因此 A-with 不是独立模型采样，相关说明已如实写入 `ab_summary.json` 与 `SUBMISSION.md`。本地无 Ghostscript，EPS 无 GS 时依 companion PDF/header 测量并标 `WARN`。