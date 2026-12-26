"""Default horizontal camera prompt shared by desktop and Web."""

_ROOM_CONSTRAINTS = (
    "保持原拍摄高度与俯仰角不变，只改变水平左右机位。"
    "严格保留原图中所有家具的款式、摆件细节、墙面材质、地板纹理、色彩搭配、灯光氛围以及它们之间的相对空间位置，"
    "绝不改变原有物品的样貌和摆设。遵循真实的3D空间透视关系，自然合理地延伸展现原视角未拍到的侧墙与角落细节，"
    "使其与原房间装修风格完全无缝统一。写实室内摄影质感，光影自然。"
)

DEFAULT_CAMERA_PROMPT = (
    "将拍摄机位围绕房间向{direction}平移旋转{angle}度，"
    "生成参考图中同一个房间的侧{angle}度角透视效果图。"
    + _ROOM_CONSTRAINTS
)

WEB_CAMERA_PROMPT = (
    "将拍摄机位围绕房间向{direction}平移旋转{angle}度，"
    "拍摄主体为{subject}，生成参考图中同一个房间透视效果图。"
    + _ROOM_CONSTRAINTS
)
