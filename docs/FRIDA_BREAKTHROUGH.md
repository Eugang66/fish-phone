# Frida 方案突破报告

> 2026-12-01 · 纯手机端读取微信聊天记录
> 状态：**技术路径完全打通，差最后一步**

---

## 一、已完成的突破

### 1. Frida 能 attach 微信 8.0.80 ✅

```
frida-server 17.9.1（设备上已有）
spawn 模式绕过反调试
微信进程正常控制
```

### 2. 找到 `libWCDB.so`（注意大写 W）✅

```
之前失败的原因：找的是 'wcdb' 小写，实际是 libWCDB.so
模块: libWCDB.so  4208KB  3328 个导出符号
```

### 3. 成功 hook `sqlite3_key` 并抓到密钥 ✅

```
hook 目标:
  sqlite3_key    @ libWCDB.so + 偏移
  sqlite3_key_v2 @ libWCDB.so + 偏移

捕获: 31 个密钥调用
```

**抓到的真实密钥**：

```
len=7   afb4742     ← 传统 7 位口令
len=7   fa72614
len=7   83b3eea
len=7   445666f
len=99  x'c7c0fd1aedcd5e3c7f3e62e8105d3533e64a6b674069f3674bcf1c76ca0b46134cb56988aa48d871d3ffefe539b5c91b'
```

**99 字节的关键结构**：

```python
x' <64 hex = 32字节 AES key> <32 hex = 16字节 salt> '
   └─ key:  c7c0fd1a...ca0b4613
   └─ salt: 4cb56988aa48d871d3ffefe539b5c91b
```

### 4. 验证密钥正确 ✅

遍历 41 个数据库，**`enFavorite.db` 的 salt 完全匹配**：

```
raw key salt:        4cb56988aa48d871d3ffefe539b5c91b
enFavorite.db 前16字节: 4cb56988aa48d871d3ffefe539b5c91b
                     ✅ 完全一致
```

**这证明抓到的 key 是真实的。**

### 5. 直接抓解密后的明文 ✅

**这是最关键的一步。** hook `aes_v8_cbc_encrypt`，在解密后读输出缓冲区：

```
解密 len=992  head=04000202104020202d98805e000005cc
解密 len=1008 head=05000000440275000000016503eb03e6
解密 len=1008 head=0d030a000800260003770312027102d7
解密 len=1008 head=00000000 64656661 756c7420 2727202c
                              ↑ "d e f a u l t ' ' ,"
解密 len=1008 head=0d02380005004e00020300f4025d00bd
```

**第五行 `default '',` 是 SQLite DDL 语句的明文！**

**结论：数据确实被解密了，明文就在内存里，我们抓到了。**

---

## 二、差最后一步

### 问题：页格式不是标准 SQLite

```
标准 SQLite 页头：  53 51 4c 69 74 65 20 66 6f 72 6d 61 74 20 33 00
                    "SQLite format 3\0"

我们抓到的：        04 00 02 02 10 40 20 20 2d 98 80 5e ...
                    ↑ 不是标准头
```

但里面确实有 SQLite 的数据（`default '',` 是 DDL）。

**说明**：WCDB 修改了 SQLCipher 的页格式，或者：
- 第一页是特殊格式（元数据）
- 后续页是标准格式

### 需要做的

```
1. 抓完整的页（不只前 16 字节）
2. 判断哪些页是「数据页」哪些是「元数据页」
3. 用 SQLite 的页结构解析（或者尝试跳过非标准头）
4. 或者：直接从解密后的缓冲区里提取文本
```

---

## 三、这条路的优势

对比之前的失败尝试：

| 方案 | 结果 | 原因 |
|---|---|---|
| MD5(IMEI+uin) | ❌ | 微信换算法了 |
| /proc/pid/mem Java 堆 | ❌ | 消息不在 Java 堆 |
| **Frida hook sqlite3_key** | ✅ **拿到 key** | 有效 |
| **Frida hook AES** | ✅ **拿到明文** | 有效 |

**纯手机端方案是可行的。** 社区说微信可 attach 是对的。

---

## 四、完整技术链路

```
① frida-server 17.9.1 运行
      ↓
② spawn 微信（暂停）
      ↓
③ 注入脚本，快速轮询等 libWCDB.so 加载
      ↓
④ hook sqlite3_key → 抓密钥
      ↓
⑤ hook aes_v8_cbc_encrypt → 抓解密后的页
      ↓
⑥ 从明文页里提取数据  ← 差这一步
```

---

## 五、代码位置

```
scripts/wechat_read/
├── hook_early.py           ✅ 成功抓 key（关键脚本）
├── hook_aes_pages.py       ✅ 成功抓明文页
├── hook_pragmas.py         ✅ 确认 WCDB 用哪些 PRAGMA
├── hook_cipher_params.py   ⚠ 返回值是对象指针，没解析出来
├── hook_params_v2.py       ⚠ 同上
├── find_matching_db.py     ✅ salt 匹配验证
├── decrypt_with_frida_key.py ⚠ 离线解密参数没对上
├── probe_params.py         ⚠ 参数测绘失败
└── wcdb_keys.json          ✅ 抓到的 31 个密钥
```

---

## 六、下一步选项

### 选项 A：继续抓完整页，重建数据库

```
hook aes_v8_cbc_encrypt
把每次解密的完整输出 dump 到文件
按页序号拼装
处理非标准页头
```

**工作量**：中等，但能拿到完整数据。

### 选项 B：直接提取明文文本

```
既然已经能抓到解密后的缓冲区
直接在缓冲区里搜索聊天内容
```

**优点**：简单
**缺点**：不结构化，难以关联会话

### 选项 C：找正确的离线解密参数

```
已知 key 和 salt
只需要找对 page_size / reserve / KDF 参数
```

**工作量**：小，但试了很多组合没成功

---

## 七、我的建议

**选项 A 最彻底**：抓完整页 → 重建一个可用的 SQLite 文件。

具体做法：
1. hook `aes_v8_cbc_encrypt`，把 `out` 指针的完整内容（按 len）dump
2. 同时记录文件偏移（从 SQLCipher 的偏移参数推）
3. 拼装成完整文件
4. 尝试用 SQLite 打开

这个方案**绕过了所有参数问题**，因为数据是微信自己解密的。

**要我现在做选项 A 吗？**
