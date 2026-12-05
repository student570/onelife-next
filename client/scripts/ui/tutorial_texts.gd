class_name TutorialTexts
extends RefCounted
## Complete Chinese step guidance dictionary, map names, progress parser, and tag extractor for OHOL tutorial maps.

const DEFAULT_WELCOME_TEXT: String = "欢迎来到新手教程！沿着走廊向右探索，按顶部提示学习移动、觅食、制作工具与生火。"
const DEFAULT_FALLBACK_TEXT: String = "继续沿着教程走廊向前探索，留意沿途的食物、工具、箱子与火堆。"
const DEFAULT_COMPLETED_TEXT: String = "恭喜完成新手教程！你已掌握生存与生火基础，点击下方按钮即可进入正式世界。"
const TUTORIAL2_WELCOME_TEXT: String = "欢迎来到进阶生存教程！沿走廊向西探索，留意躲避响尾蛇并利用慢火点亮终点火炬。"
const TUTORIAL2_COMPLETED_TEXT: String = "【进阶教程通关！】你已掌握躲避危险与慢火点炬技巧！点击下方按钮即可进入正式世界。"

const STEP_TEXTS: Dictionary = {
	"tutorial 1": "【步骤 1 · 移动】左键点击地面或使用 WASD 移动，沿着走廊向右前进，开启新手教程。",
	"tutorial 1001": "【指引 · 快捷操作】左键点击物体可拾取或交互，E 键拾取、Q 键放下，随时可按 H 查看快捷键。",
	"tutorial 1002": "【指引 · 开关木门】走近闭合的木门，左键点击即可打开或关闭木门并穿过。",
	"tutorial 1003": "【指引 · 跳过通道】若你已是老玩家，可打开南侧木门前往跳关室，直接点亮终点火炬结束教程。",
	"tutorial 1004": "【跳关通道】继续向南走即可到达跳关室，准备好后可点亮终点火炬直接进入正式世界。",
	"tutorial 1005": "【跳关终点】从柴堆取出一份引火柴放入炭火堆，再用长直木棍引燃成火把，最后点亮终点火炬即可通关！",
	"tutorial 2": "【步骤 2 · 穿过木门】左键点击打开木门，继续向东进入觅食教学区。",
	"tutorial 3": "【步骤 3 · 采摘野洋葱】走近野生洋葱，左键点击摘取，然后点击自己（或按进食键）吃下补充饱食度。",
	"tutorial 4": "【步骤 4 · 留意饱食度】画面左下角显示饱食度条，旅途中要不断寻找并进食沿途的野生食物。",
	"tutorial 5": "【步骤 5 · 拾取木枝】左键拾取地上的直木枝并带在身上，Q 键或点击空地可以放下物品。",
	"tutorial 6": "【步骤 6 · 坚硬大岩石】这是大硬石（Big Hard Rock），你可以用普通圆石敲击它来打制锋利石片。",
	"tutorial 601": "【补充 · 石器基础】继续向右走，地上有可拾取的圆石与大硬石，试试亲手打造你的第一件工具。",
	"tutorial 7": "【步骤 7 · 制作尖石】拾起地上的圆石，对着旁边的大硬石左键使用，即可敲打出锋利的尖石（Sharp Stone）。",
	"tutorial 8": "【步骤 8 · 携带工具】尖石是最核心的原始工具：可用来挖牛蒡、削木枝、剥兔皮，随身带上它继续前进。",
	"tutorial 9": "【步骤 9 · 挖掘牛蒡】手持尖石左键点击野生牛蒡将其挖出，放下尖石后空手拾取牛蒡根即可食用。",
	"tutorial 10": "【步骤 10 · 野生食物】野生胡萝卜与野生大蒜可直接采摘食用，多吃不同种类食物能获得美食加成（+Yum）。",
	"tutorial 1010": "【指引 · 美食加成】连续吃下未吃过的新食物会叠加 +Yum 额外饱食度，让你走得更远。",
	"tutorial 1011": "【指引 · 珍惜资源】每种野生植物采完后不会立刻重生，请合理利用沿途补给。",
	"tutorial 11": "【步骤 11 · 沼泽与芦苇】前方进入沼泽地形，芦苇可用来编织篮子；继续向东并打开前方木门。",
	"tutorial 1101": "【指引 · 穿过木门】左键点击竖向木门打开通道，进入容器与生火演示区。",
	"tutorial 12": "【步骤 12 · 容器与木箱】南侧房间内有木箱、门与永恒炭火堆，可练习从箱子存取物品与添柴生火。",
	"tutorial 1201": "【箱子练习】右键点击木箱可取出或放入物品；把箱里的引火柴拿出来试试添火吧。",
	"tutorial 1202": "【添柴练习】手持引火柴（Kindling）左键点击炭火堆即可燃起明火，靠近火堆能迅速取暖。",
	"tutorial 1203": "【槽位木箱】旁边是多格槽位木箱，右键可逐格取出里面的尖石与牛蒡根。",
	"tutorial 13": "【步骤 13 · 靠近火堆】火堆会散发热量，注意观察体温表：保持居中舒适体温可大幅减缓饥饿消耗。",
	"tutorial 14": "【步骤 14 · 室内保暖】走进铺有木地板并带墙体与火堆的室内房间，室内保温效果远胜野外。",
	"tutorial 15": "【步骤 15 · 穿戴冬装】从篮子和木箱中取出兔皮鞋、兔皮帽、海豹皮大衣与腰布，点击自己穿上抵御严寒。",
	"tutorial 1501": "【指引 · 装备栏】穿好的衣物会显示在底部装备栏中，前方即将进入极寒雪地，请务必穿暖！",
	"tutorial 16": "【步骤 16 · 穿越雪地与沙漠】雪地极冷、沙漠极热，穿过极端气候区时注意体温与饱食度变化。",
	"tutorial 1601": "【沙漠提示】炎热沙漠会加快水分与饥饿消耗，可脱下厚重冬装并采摘仙人掌果补充体力。",
	"tutorial 17": "【步骤 17 · 准备制作工具】前方将学习利用乳草、木枝与石头合成绳索与石斧，这是迈向文明的关键。",
	"tutorial 18": "【步骤 18 · 采集乳草】等待乳草结果（Fruiting Milkweed）后空手采摘乳草茎，两根茎合成线，两根线合成绳。",
	"tutorial 19": "【步骤 19 · 削制木柄】手持尖石对直木枝使用两次，依次削成长直木棍（Long Straight Shaft）与短木柄（Short Shaft）。",
	"tutorial 1901": "【合成石斧 ①】将绳子绑在短木柄上，制成绑绳短柄（Tied Short Shaft）。",
	"tutorial 1902": "【合成石斧 ②】再将尖石装到绑绳短柄上，即可得到一把实用的石斧（Stone Hatchet）！",
	"tutorial 1903": "【合成石斧 ③】手持石斧左键劈砍直木枝，就能获得生火必备的引火柴（Kindling）。",
	"tutorial 1921": "【提示 · 配方图鉴】任何时候按 T 键都能打开配方图鉴，查询手中物品的全部合成路径。",
	"tutorial 20": "【步骤 20 · 点亮终点火炬】用引火柴点燃永恒炭火堆成明火 -> 用长直木棍引燃成火把 -> 点亮终点火炬通关！",
	"tutorial 2001": "【提示房间】南侧小房间留有备用衣物、石块与木枝；点亮终点火炬即可完成新手教程。",
	"tutorial 21 done": "【教程通关！】你已成功点亮终点火炬，掌握了生存、制作与生火核心技巧！点击下方按钮进入正式世界。",
	"tutorial 22": "【进阶练习 · 自由工坊】向东进入开放练习区，这里备有粘土、芦苇、铁矿与兔洞供你自由演练。",
	"tutorial 2201": "【进阶通道】已通关的玩家仍可在此练习钻木取火与进阶制造，或随时点击顶部按钮进入正式世界。",
	"tutorial 23": "【进阶 · 沼泽芦苇】采集两束芦苇可编织成篮子（Basket），随身携带最多 3 件物品。",
	"tutorial 24": "【进阶 · 杜松与树木】树木与树枝是木材与生火燃料的主要来源，按 T 可查完整木工链。",
	"tutorial 25": "【进阶 · 乳草循环】乳草会在幼苗、开花、结果之间周期生长，采摘前请留意是否进入结果期。",
	"tutorial 26": "【进阶 · 枫树与资源】继续向东进入综合资源场，内含燧石、粘土矿、兔洞与铁矿。",
	"tutorial 27": "【进阶 · 铁器时代起点】采集粘土制作陶碗、用燧石与铁矿练习冶炼，准备迎接正式世界的多人合作。",
	"tutorial 2701": "【隐藏出口】砍倒北侧白松树即可走出教程围墙，探索更广阔的荒野。",
	"tutorial 28": "【钻木取火 ①】欢迎来到钻木取火练习区！这里教你如何不依赖现成火源从零生火。",
	"tutorial 29": "【钻木取火 ②】先用乳草茎合成线与绳子，再用尖石把弯木枝削成弓形木柄。",
	"tutorial 30": "【钻木取火 ③】将绳子绑在弯木柄上制成火弓（Fire Bow），再准备一根短直木棍作钻杆。",
	"tutorial 31": "【钻木取火 ④】用火弓组合短木棍制成弓钻（Bow Drill），并准备引火叶或树皮作火绒。",
	"tutorial 32": "【钻木取火 ⑤】用弓钻在长木棍上钻出火星，迅速转移到火绒上吹燃，再添入引火柴升起篝火。",
	"tutorial 33": "【钻木取火 ⑥】用长直木棍在明火上点燃火把，即可将火种带往营地各处。",
	"tutorial 34": "【钻木取火 ⑦】掌握从零取火后，你已具备在荒野独自建立夏娃营地的能力！",
	"tutorial 99 done": "【教程完成！】你已完成全部新手训练，点击下方按钮立即进入正式世界开启人生。",
}

const TUTORIAL2_STEP_TEXTS: Dictionary = {
	"tutorial 1": "【进阶步骤 1 · 向西行进】沿走廊向西前进，留意沙漠与荒野沿途的响尾蛇动向，保持安全距离绕行。",
	"tutorial 2": "【进阶步骤 2 · 躲避响尾蛇与慢火点炬】绕开潜伏的响尾蛇，备好引火柴与长直木棍，利用慢火燃起火把并点亮终点火炬通关！",
	"tutorial 21 done": TUTORIAL2_COMPLETED_TEXT,
	"tutorial 99 done": TUTORIAL2_COMPLETED_TEXT,
}


static func get_map_display_name(map_name: String) -> String:
	var key: String = map_name.strip_edges().to_lower()
	if key == "tutorial1":
		return "基础新手教程"
	if key == "tutorial2":
		return "进阶生存教程"
	var clean: String = map_name.strip_edges()
	return clean if clean != "" else "新手教程"


static func _parse_step_number(step_tag: String) -> int:
	var key: String = step_tag.strip_edges().to_lower()
	if not key.begins_with("tutorial"):
		return 0
	var rest: String = key.substr(8).strip_edges()
	if rest == "":
		return 0
	var tokens: PackedStringArray = rest.split(" ", false)
	if tokens.is_empty():
		return 0
	var num_str: String = tokens[0]
	if num_str.is_valid_int():
		return int(num_str)
	return 0


static func get_step_progress_label(step_tag: String, map_name: String, completed: bool) -> String:
	var key: String = step_tag.strip_edges().to_lower()
	if completed or key.ends_with("done"):
		return "已通关"
	var map_key: String = map_name.strip_edges().to_lower()
	var n: int = _parse_step_number(key)
	if map_key == "tutorial2":
		var step2: int = 1
		if n >= 1 and n <= 2:
			step2 = n
		elif n >= 100:
			step2 = clampi(int(n / 100), 1, 2)
		return "第 %d/2 步" % step2
	if (n >= 22 and n <= 34) or n == 2201 or n == 2701:
		return "进阶练习"
	if n >= 1001 and n <= 1005:
		return "第 1/21 步"
	if n >= 600:
		var major: int = int(n / 100)
		if major >= 22:
			return "进阶练习"
		return "第 %d/21 步" % clampi(major, 1, 21)
	if n >= 1 and n <= 21:
		return "第 %d/21 步" % n
	return "第 1/21 步"


static func get_step_text(step_tag: String, map_name: String = "") -> String:
	var key: String = step_tag.strip_edges().to_lower()
	var map_key: String = map_name.strip_edges().to_lower()
	if map_key == "tutorial2":
		if key == "":
			return TUTORIAL2_WELCOME_TEXT
		if TUTORIAL2_STEP_TEXTS.has(key):
			return str(TUTORIAL2_STEP_TEXTS[key])
		if key.ends_with("done"):
			return TUTORIAL2_COMPLETED_TEXT
	if key == "":
		return DEFAULT_WELCOME_TEXT
	if STEP_TEXTS.has(key):
		return str(STEP_TEXTS[key])
	if key.ends_with("done"):
		return DEFAULT_COMPLETED_TEXT
	return DEFAULT_FALLBACK_TEXT


static func extract_tutorial_tag(obj_def: Dictionary) -> String:
	if obj_def.is_empty():
		return ""
	var tags_v: Variant = obj_def.get("tags", null)
	if tags_v is Dictionary:
		var tags_d: Dictionary = tags_v
		var inline_v: Variant = tags_d.get("inline_tags", null)
		if inline_v is Array:
			var inline_arr: Array = inline_v
			for item_v: Variant in inline_arr:
				var s: String = str(item_v).strip_edges()
				if s.to_lower().begins_with("tutorial"):
					return s
		var raw_desc: String = str(tags_d.get("raw_description", "")).strip_edges()
		if raw_desc != "":
			var extracted: String = _extract_from_raw_description(raw_desc)
			if extracted != "":
				return extracted
	var top_raw: String = str(obj_def.get("raw_description", "")).strip_edges()
	if top_raw != "":
		return _extract_from_raw_description(top_raw)
	return ""


static func _extract_from_raw_description(raw_desc: String) -> String:
	var parts: PackedStringArray = raw_desc.split("#")
	for idx: int in range(1, parts.size()):
		var seg: String = parts[idx].strip_edges()
		if seg.to_lower().begins_with("tutorial"):
			return seg
	return ""
