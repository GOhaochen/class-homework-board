# 节假日数据文件

本目录保存国务院办公厅公布的法定节假日与调休补班日，按年份放在
`YYYY.txt` 中，由 `homework_board/holidays.py` 启动时加载。新增年份只需添加
`YYYY.txt`，无需修改 Python 代码或重新编译 `.pyc`。

## 文件格式

每行一条记录，空行和 `#` 之后的注释会被忽略：

```text
holiday YYYY-MM-DD YYYY-MM-DD 名称     # 假期区间（含首尾两天）
workday YYYY-MM-DD 名称                # 调休上班日（周末补班，按工作日计算）
```

规则：

- 文件名必须为四位年份，例如 `2028.txt`；日期必须属于该文件年份。
- 假期起止日期须符合 `YYYY-MM-DD`，起始日不能晚于结束日；不同假期区间不能重叠。
- 调休上班日不能落在假期区间内。
- 建议保留来源、成文日期、链接和核实日期，便于下次核对。
- 某个年份文件缺失、为空或格式有误时，该年份自动回退为“周一至周五”，程序不会崩溃；
  错误信息会写入日志（`homework_board.holidays` logger）。

## 当前年份与来源

| 文件 | 依据 | 成文日期 | 核实日期 |
| --- | --- | --- | --- |
| `2026.txt` | 国办发明电〔2025〕7号 | 2025-11-04 | 2026-12-26 |
| `2027.txt` | 国办发明电〔2026〕10号 | 2026-11-05 | 2026-12-26 |

2027 年安排已按中国政府网通知原文核对：
<https://www.gov.cn/zhengce/content/202611/content_7085101.htm>

## 打包注意（无源码发布）

发布无源码包时，`homework_board/holidays.pyc` 需要与整个 `homework_board/holidays/`
目录一起打包。程序通过 `holidays.pyc` 所在目录查找同级的 `holidays/` 文件夹，
因此不要把本目录当作 `.py` 源码删除。校验方法：解压后确认存在
`homework_board/holidays/2026.txt` 与 `homework_board/holidays/2027.txt`，
启动后默认截止日期仍会跳过 2027 年元旦/春节等假期。

注意：**不要在本目录中添加 `__init__.py`**。本目录只是数据文件夹，模块是旁边的
`holidays.py` / `holidays.pyc`；若变成 Python 包会遮蔽模块加载。
