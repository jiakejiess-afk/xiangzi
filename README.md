# Amazon Ecommerce Image Pro

用于 Amazon.de 的德语商品图制作与审核。工作流见 [SKILL.md](SKILL.md)。

## 使用

在支持 Skill 的环境中加载本目录，并提供产品实拍、数量、用途及可选竞品链接。图片生成与编辑依赖当前会话的 ChatGPT 原生图像工具。GitHub 仅用于保存与管理版本，上传后不会自动生图。

默认输出 7 张 1200×1500 主副图、7 张 1464×600 电脑 A+ 和 7 张 600×450 手机 A+。各图独立制作，用户审核后打包。

## 项目管理

需要 Python 3.9+，图片检测与打包需 Pillow。以下命令在仓库根目录执行，项目文件存放在仓库之外。

```bash
python scripts/project.py init ../my-product
python scripts/project.py status ../my-product
```

脚本只管理项目、校验和打包。请勿提交客户图片、产品原始素材、审批记录或密钥。
