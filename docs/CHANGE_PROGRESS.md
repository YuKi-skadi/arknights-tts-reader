# 修改进度记录（Change Progress Log）

> **文档定位**：本文件作为**待确认改动的暂存记忆表**，用于记录尚未经用户最终确认、尚未同步进项目正式详情文档（[ARCHITECTURE.md](./ARCHITECTURE.md)、[UI_ARCHITECTURE_AND_DESIGN_SPEC.md](./UI_ARCHITECTURE_AND_DESIGN_SPEC.md)、[DATA_SCHEMA_AND_API_CONTRACTS.md](./DATA_SCHEMA_AND_API_CONTRACTS.md)）的修改内容。

## 使用与清理约定

1. **何时写入**：开始一项新修改时，在此新增一条记录，注明修改内容、状态与时间戳（精确到分钟）。
2. **状态流转**：
   - `待定`：已提出想法或需求，尚未确定方案或暂缓实施。
   - `进行中`：正在编写代码或排查问题。
   - `已完成（待确认同步）`：代码与验证已完成，等待用户验收确认，**暂不删除**。
3. **何时删除**：当**用户确认完成**，并且改动结论已同步更新进对应的项目正式详情文档（如 `ARCHITECTURE.md`、`UI_ARCHITECTURE_AND_DESIGN_SPEC.md` 等）后，**直接删除该条记录**，避免过期记录堆积。

---

## 当前记录

> 暂无待确认记录。
