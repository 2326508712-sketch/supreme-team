# AI 记录机制部署
将本包内容合并到项目仓库根目录（已有同名文件时先人工合并，不覆盖）。在 openEuler 或 Git Bash 中运行 `sh install_ai_tracking.sh`。每位成员每次新 clone 后均需安装。使用 `git add` 暂存实际文件，`git commit` 填写模板；纯人工提交填写 AI-Assisted: No，删除其他空字段。AI 辅助提交填写 Yes、编号（多个编号用逗号分隔）、工具、模型、范围及真实审核状态。

首次提交可填写 AI-Record: AI-0001, AI-0002；AI-Tool: ChatGPT；AI-Model: GPT-6.2；AI-Scope: AI tracking setup；Human-Review: Pending（如尚未审核）。

本地 hook 只检查基本字段与交互文件存在性，不能证明真实性，也可被绕过；不等同于 GitLab 服务端强制校验。不要提交密码、令牌或无关私人信息。原始交互如需脱敏，应注明脱敏范围并保留合规的原始归档。每周核对台账、实际提交、原始交互与验证记录。提交前将 AI 成果与人工贡献汇总到设计文档、开发文档及 PPT。
