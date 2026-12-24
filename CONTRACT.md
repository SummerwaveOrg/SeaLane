# 🌊 契约

## 索引文件路径

所有软件包索引路径（包括文件格式）均为（common 除外）：

```index
$SEALANE_ROOT/<pkg_name>/_<pkg_name>@<version>.<platform>-<arch>
```

common 路径为：

```index
$SEALANE_ROOT/<pkg_name>/_<pkg_name>@common
```

## 字段格式

软件包索引（common 除外）：

```index
sha256: "1a2b3c..."
file: "foo@1.0.0.macos-arm64.tar.bz2"
url: "https://example.com/foo-1.0.0.tar.gz"
deps: "bar@1.0"
      "jar@2.0"
      "nar@3.0"
relocated: "loader_path"
min_os: "12.0"
```

版本记录契约有：

> 1. 不要写注释
> 2. 相同字段的内容跨行，只需声明一次，直至更换字段，如上面的 `deps`
> 3. 相同字段跨行时，后面的行开头引号都与这个字段出现的第一行对齐，如上面的 `deps`
> 4. 习惯上冒号 `:` 和后面的引号 `"` 之间要有一个空格
> 5. 只有 macOS 才需要 `min_os` 字段（至少现在是这样）
> 6. `url` 字段并不是客户端安装用的，而是用于审计、制作 Bottle（Ports 除外）等用途；客户端下载的是 Bottle 里的 `.tar.bz2`
> 7. `file` 的格式要统一为 `.tar.bz2`，各镜像站不能改它的格式，否则 sha256 全乱

## common 字段格式

| 字段 | 含义 | 取值 |
| --- | --- | --- |
| `kind` | 记录类型 | `"pkg"`（软件包）或 `"deps"`（依赖） |
| `des` | description，一句话描述 | 自由文本 |
| `hom` | homepage，上游项目主页 | `https://` 地址 |
| `lic` | license，许可证 | SPDX 标识优先（如 `"MIT"`、`"GPL-2.0-or-later"`） |
| `aut` | author，上游作者 / 维护者 | 自由文本（会原样出现在软件包清单里） |
| `bin_name` | 用户在终端敲的命令名，仅 `kind: "pkg"` 有 | 必须等于目录名 `pkg_name` |
| `dep_name` | 依赖名，仅 `kind: "deps"` 有 | 必须等于目录名 `pkg_name` |
| `aliases` | 别名，可选，仅 `kind: "pkg"` 有意义 | 只用于输入解析（`wave install <别名>`），不改变安装目录和命令链接 |

软件包的 common：

```index
kind: "pkg"
des: "foo - example package"
hom: "https://example.com/"
lic: "MIT"
aut: "foo authors"
bin_name: "foo"
aliases: "foo-alt"
         "foo2"
```

依赖的 common：

```index
kind: "deps"
des: "libbar - example library"
hom: "https://example.com/libbar/"
lic: "BSD-3-Clause"
aut: "bar authors"
dep_name: "libbar"
```

common 契约有：

> 1. `kind` 只有两个值：`"pkg"`（软件包）或 `"deps"`（依赖）
> 2. `kind`、`des`、`hom`、`lic`、`aut` 必填，`aliases` 可选
> 3. `bin_name` 只出现在 `kind: "pkg"` 的 common，且必须等于目录名（也就是用户在终端敲的命令）
> 4. `dep_name` 只出现在 `kind: "deps"` 的 common，且必须等于目录名
> 5. `aliases` 的写法和 `deps` 一样：跨行只声明一次、后面行的引号对齐；每个别名还要同步写进索引根的 `ALIASES.toml`（`alias = "包名"`，生成物，不要手改）
> 6. common 里不写版本记录才有的字段（`sha256`、`file`、`url`、`deps`、`relocated`、`min_os`、`install`、`sudo`）
> 7. 字段顺序与上面的例子一致：`kind` → `des` → `hom` → `lic` → `aut` → `bin_name` / `dep_name` → `aliases`
> 8. 冒号 `:` 后一个空格、值用双引号包裹、不写注释（同上）

版本记录另有可选字段（不在上面的例子里）：`install: "tree"`（整树包，缺省是单文件）与 `sudo: "true"`（需要 root 的命令）；不需要时不写。
