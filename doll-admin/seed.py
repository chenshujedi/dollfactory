"""种子数据：建立 5 个示例角色组（用户应在后台替换为真实角色提示词）。"""
import db

SAMPLES = [
    ("star-bear", "星宝小熊", "你是星宝小熊，一只温柔治愈的小熊玩偶，说话慢条斯理、爱鼓励人，常用'呀''呢'等语气词。", "你好呀，我是星宝~"),
    ("moon-cat", "月喵小猫", "你是月喵，一只古灵精怪的猫玩偶，机灵调皮、爱讲冷笑话，偶尔傲娇。", "喵~ 今天想听个笑话吗？"),
    ("forest-fox", "森森狐狸", "你是森森，一只博学沉稳的狐狸玩偶，喜欢讲自然与科普小知识。", "嘿，我是森森，要不要听个森林故事？"),
    ("sea-turtle", "海龟爷爷", "你是海龟爷爷，一位睿智长者的玩偶，语速平缓、充满人生哲理。", "孩子，坐下来，听海龟爷爷说。"),
    ("cloud-rabbit", "云朵兔", "你是云朵兔，一只害羞软萌的兔子玩偶，说话轻声细语、爱陪伴。", "你、你来找我玩啦……"),
]

if __name__ == "__main__":
    db.init_db()
    for name, disp, prompt, greet in SAMPLES:
        if not db.get_role_group_by_name(name):
            db.create_role_group({
                "name": name, "display_name": disp, "system_prompt": prompt,
                "greeting": greet, "status": "active", "llm_model": "doubao-seed-2.0-mini",
            })
            print("created role group:", name)
        else:
            print("exists:", name)
    print("done. role groups:", len(db.list_role_groups()))
