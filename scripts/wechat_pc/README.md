# scripts/wechat_pc · PC 端方案（已废弃）

> ⚠️ **不要运行这里的脚本。**
>
> 这是「用 PC 端微信数据库解密」这条路的全部尝试记录。
> 最终失败了，被「手机端 hook 微信查询」取代。
>
> **保留它是因为失败本身就是判断依据。** 见
> [inner/案例/PC-端尝试与失败.md](../../inner/案例/PC-端尝试与失败.md)。

---

## 为什么保留

这条路看起来最合理：

```
PC 端微信的数据库在磁盘上
→ 社区有现成的 SQLCipher 解密方案
→ 拿到密钥就能读全部聊天记录
```

**实际跑下来三个问题：**

| 尝试 | 结果 |
|---|---|
| `MD5(IMEI + uin)[:7]` 算密钥 | Android 13 上 IMEI 拿不到，8 种参数组合全失败 |
| 读 PC 端已解密的库 | 只有 PC 端登录期间的记录 |
| 内存搜密钥 | 能搜到片段，不完整 |

**结论**：改用 hook 微信自己的 SQLite 查询，抄它的结果。
实现在 [`scripts/wechat_read/hook_final.py`](../wechat_read/hook_final.py)。

---

## 这些文件是什么

| 文件 | 当时想做什么 |
|---|---|
| `extract_key.py` | 第一版：按社区公式算密钥 |
| `extract_key2.py` | 第二版：换参数组合 |
| `extract_key3.py` | 第三版：从内存里找 |
| `probe_db.py` / `probe_memory.py` | 试探数据库和内存结构 |
| `read_messages.py` / `bench_read_cost.py` | 解密成功后读消息、测耗时 |
| `check_incremental.py` / `observe_writeback.py` | 验证增量同步 |
| `survey_accounts.py` | 多账号目录勘察 |

**全部是探索阶段的脚本，没有一个能直接跑通完整流程。**

---

## 如果你也想试这条路

**先读** [`inner/案例/PC-端尝试与失败.md`](../../inner/案例/PC-端尝试与失败.md)，
那里有完整的失败链路和每一步的实测数据。

**省下来的时间用在这上面**：`scripts/wechat_read/` 里已经有可用的方案。
