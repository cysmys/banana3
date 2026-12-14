# 生成风格提示词库

此目录专供输入框下方的“风格”选择器使用，与 `style_presets`（左侧“调整风格”工具）完全独立。

将风格缩略图放入本目录，并在 `styles.json` 的 `styles` 数组添加配置。图片仅用于选择器展示，不会随生成请求上传；请求只会附加对应的 `prompt`。

```json
{
  "styles": [
    {
      "id": "warm-minimalism",
      "category": "室内风格",
      "name": "暖调极简",
      "image": "warm-minimalism.jpg",
      "prompt": "暖调极简室内设计，低饱和米白与浅木色，简洁克制的线条，柔和自然光。"
    }
  ]
}
```

`name` 和 `prompt` 必填，`image` 可暂时留空，`category` 可选；列表会按配置顺序显示并支持鼠标滚轮浏览。保存 `styles.json` 后重新打开选择器即可读取更新。
