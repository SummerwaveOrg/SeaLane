# 🌊 契约

## 索引文件路径  

所有软件包索引路径（包括文件格式）均为（common除外）：  

```index
$SEALANE_ROOT/<pkg_name>/_<pkg_name>@<version>.<platform>-<arch>
```

common路径为：  

```index
$SEALANE_ROOT/<pkg_name>/_<pkg_name>@common
```

## 字段格式  

软件包索引（common除外）：  
```index
sha256: "1a2b3c..."
file: "foo@1.0.0.macos-arm64.tar.bz2"
url: "example.com"
deps: "bar@1.0"
      "jar@2.0
      "nar@3.0"
relocated: "loader_path"
min_os: "12.0"
```

契约有：  

> 1.不要写注释
> 2.相同字段的内容跨行，只需声明一次，直至更换字段，如上面的 `deps`
> 3.相同字段跨行时，后面的行开头引号都与这个字段出现的第一行对齐，如上面的 `deps`
> 4.习惯上冒号 `:` 和后面的引号 `"` 之间要有一个空格
> 5.只有 macOS 才需要 `min_os` 字段（至少现在是这样）
> 6. `url` 字段并不是客户端安装用的，而是用于审计、制作 Bottle （Ports除外） 等用途。客户端下载的是 <Bottle>.tar.bz2
>7. 格式要为 `.tar.bz2` ，各镜像站不能修改其格式，否则 SHA256 全乱

common：  

