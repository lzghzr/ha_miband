---
name: ha-miband-update
description: 检查和更新 ha_miband 支持的小米手环、手表与 Redmi Watch。用于查看周检、判断新型号能否入库、复核已有型号的 MIoT 广播规格，以及人工处理未知 objectid 或待核验型号。
---

# 小米手环设备更新

## 日常先看 GitHub Actions

打开 [设备更新检查](https://github.com/lzghzr/ha_miband/actions/workflows/device-check.yml)，优先看最近一轮；需要刷新时，在 `main` 手动触发并保留默认的 `dry_run=true`。定时触发配置为每周一 03:17 UTC。手动 dry-run 会在 runner 中生成候选文件供检查，不提交、不发版，也不创建或更新 issue。

从该轮的 `device-check-output` 下载 `report.json`。用 JSON 判定结果，`pipeline.log` 只用于排障。核对运行对应的提交：绿勾说明该轮跑完，不等于发生了入库或发布。没有报告时先看失败步骤，不当作「没有新设备」。

| 报告结果 | 处理方式 |
| --- | --- |
| `new_devices` | 按 PID 发现的候选清单，不等于可入库。 |
| `supported` | 只有 `unknown_objectids`、`incompatible_objects` 均为空且本轮无阻断，才能入库。 |
| `unsupported`：`not_registered` / `no_objectids` | 目录缺项且直查 v1 返回 404，或无适用对象。正式周检更新不支持 issue 和状态，不因此单独发版。 |
| `rechecked` | 复查目录内此前登记为 `no_objectids` 的设备。仍无对象只留报告；发现对象后走原入库或人工核验流程，成功入库时移除旧状态。 |
| `unsupported`：`already_recorded` | 同一型号已有不支持记录，却出现新 PID。人工核对新 PID，不自动继承旧结论或登记新 PID。 |
| `unreleased` | 目录只有未发布规格；不登记为不支持，下轮再查。 |
| `needs_manual_work=true` | 有未知对象或与解析器不兼容的规格。正式周检更新相应 issue，整轮不提交、不发版。 |
| `exit_code=2` | 抓取或规格检查失败。检查 `error` 或 `fetch_failed` 后重跑；结论未知的设备不登记，CI 整轮不提交、不发版。 |

正常定时运行或获准以 `dry_run=false` 运行时，可入库设备由 bot 更新设备表和新型号规格基线，按最新 tag 的 patch + 1 更新版本、打轻量 tag、创建 Release。若 bot 已推送入库提交和 tag、但未创建 Release，下一次无阻断的正式周检可补发；只补 bot 的入库 tag，不处理人工指定版本的发布。

## 需要人工核验时再跑本地脚本

从本 skill 目录运行；脚本会定位仓库中的 `custom_components/miband/`。PID 必须来自正式产品目录或可归属到型号的实机广播，不按型号名猜号。发现阶段从 `cn`、`de`、`us`、`ru`、`sg`、`i2` 抓取中英文目录，按 `pd_id` 合并；报告有中文用中文，没有用英文。

```bash
python3 pipeline.py --only devices --report /tmp/miband-candidates.json
python3 pipeline.py --only objectids --model miwear.watch.q66nfc --report /tmp/miband-objects.json
python3 pipeline.py --only generate --model miwear.watch.q66nfc
```

- `--only devices` 只发现候选并刷新已忽略的目录缓存，不写设备状态。
- `--model` 只限制新设备的分析范围，`new_devices` 仍列出全部候选。`--only objectids` 在分析后结束，`--only generate` 还会输出 `DeviceEntry`。
- **本地不带 `--apply` 仍会写盘。** 只要进入分析阶段，确认不支持的设备就可能写入 `known_devices.json` 的两个分区。只想预览而不改变本地状态表，优先使用 Actions dry-run。
- 新设备分析用 `objectid = eiid + 0x400 * siid + base` 计算 IID > 1000 的候选对象，属性、动作、事件的 base 分别为 `0x3C18`、`0x3D18`、`0x3E18`。已有型号的规格复查只看广播属性和事件。

人工核验通过且获准写入后，运行：

```bash
python3 pipeline.py --apply --check-existing --report /tmp/miband-report.json
git diff -- :/custom_components/miband/device.py released_specs.json known_devices.json
```

无抓取失败和待核验对象时，`--apply` 才会写设备表和新型号的规格基线。`--check-existing` 同轮复查在库型号；单用 `--apply` 不做这个复查。核对本次入库 PID 在 `device.py` 中只出现一次，新型号已写入 `released_specs.json`，再跑 `--only devices` 时该 PID 不再出现在 `new_devices`。待发布或待核验的其他型号仍可能出现。

`device.py` 按大写十六进制 PID 升序写入；单元素和空列表保持单行。设备默认名用英文 `pd_name` 去品牌前缀，取不到时用 `blt_name` 或 model；中文名用于报告和提交信息。入库提交用「新增 <中文名>」，只登记不支持型号时用「记录 <中文名> 为不支持设备」。签名、同步和推送按仓库的 `AGENTS.md` 办理。

## 复核已有型号的规格

定时任务先按 `device.py` 的型号（排除 Unknown）检查已发布规格，再发现新设备。新旧型号共用一份 MIoT 索引，每个 URN 的正文在同一轮只取一次。按数字选最高 `released` 版本。新设备仅在目录缺项时直查 v1；由直查入库的基线标为 `direct`，有正式发布记录的型号不会回退到 v1。已发布规格从目录消失或查询失败，整轮中止。目录任一区域或语言取不到有效列表也会中止，报告保留失败位置。

只复查已有型号时不抓运动健康产品目录：

```bash
python3 pipeline.py --only existing --spec-output /tmp/miband-specs --report /tmp/miband-spec-report.json
```

`existing_specs.changes` 展示对象增删、参数类型与顺序、范围和枚举变化；版本号没变也会比对内容。枚举的英文含义未变、仅旧有中文 `comment` 未返回时，只在报告和原始规格保留差异。查看 Actions 产物中的原始规格和 `specs/candidate.json`，对照 `released_specs.json` 审核；保留已有中文注释。全部差异审核完才整体替换基线；只处理部分型号就只更新对应记录。下轮确认无应通知差异后可关闭原 issue。周检不自动更新已有实体或推进它们的基线。

## 处理待核验的广播对象

- `unknown_objectids`：先确认对象的类型和语义。已有转换器能正确处理时，只在 `parser.py` 的 `xiaomi_dataobject_dict` 添加映射；确实需要新转换器时，再实现它并在 `pipeline.py` 的 `FUNC_TO_CLASS` 登记输出类型，必要时在 `const.py` 补实体枚举。
- `incompatible_objects`：报告列出已审核定义和新规格。检查对象类型、字段格式、参数顺序和相同枚举值的含义。兼容的枚举子集和中文注释变化不拦入库。先核实差异，再决定是否更新映射或基线。
- 模式事件（`eiid1105`）按本型号声明的枚举预建实体：0/1 是静音，2/3 是勿扰。

`known_devices.json` 以 PID 的字符串为 JSON 键，以记录内的整数 `pd_id` 为准。`known_devices` 用于跳过已审核的 PID；`not_supported` 保留原因及 model，`no_objectids` 的原 PID 例外，继续复查。同型号出现另一个 PID 时仍需人工核验。已入库设备由 `device.py` 过滤。
