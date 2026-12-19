---
title: MathType 公式工具验收示例
subtitle: dsh-library-mcp / mathtype
date: 2026-12-19
lang: zh-CN
---

## 一、说明

这是 `tools/mathtype` 的最小验收稿，用来检查 Pandoc 草稿、MathType OLE 转换、编号、页脚与 PDF 导出能否走通。正文中的两条公式分别来自勾股定理与基本求导公式。

## 二、公式

\\[ a^2 + b^2 = c^2 \\]

\\[ \frac{\mathrm{d}}{\mathrm{d}x}\left(\sin x\right) = \cos x \\]

两式都应当成为 Word 中可双击编辑的 MathType 对象，而不是图片或 Word 原生 OMML 公式。
