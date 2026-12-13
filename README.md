# HG v1.0.0

本地单机游戏「护肝」数据修改工具。面向已买断、可离线运行的单机游戏玩家，帮助跳过重复刷刷刷；仅供学习与技术交流。

## 功能

- 拖入 exe / 游戏目录 → 能力报告：明确哪些能读、能写、哪些只能手工处理。
- 配置 / 存档编辑：JSON / XML / YAML / INI / TOML / CSV / SQLite / Unity PlayerPrefs。
- RPG Maker 精确识别与类修改器式编辑（MV / MZ / VX Ace / VX / XP）。
- 内存扫描：所有类型、未知初值、变化筛选、常见数值变换 / 自动尝试、实时当前值。
- 写入防护：备份、回读校验、批量写、锁定防回写、只读页临时解除保护。
- 辅助能力：0~500x 变速（多方案）、指针链、硬件断点调试。
- 设置：主题、备份目录、规则库、检测更新。

## 边界

仅本地个人使用。不碰 DRM、激活验证、联网校验、反作弊；识别到受保护组件会主动拒绝。不修改 exe，不加载外部 DLL。版本检测只访问 GitHub Release，不上传本机数据。

## 运行

```bash
pip install -r requirements.txt
python run.py
```

Windows 也可直接双击 `start_HG.bat`。

## 打包

```bash
python bump_version.py 1.0.0      # 统一版本号
python build_installer.py --portable
```

产物在 `dist/installer/`：一键安装包、SHA256、免安装 zip、发布说明。

## 项目

GitHub：https://github.com/2199816672/HG
