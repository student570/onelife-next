extends SceneTree
## Regression tests for LoginScreen email format and non-empty key validation (no guest login).

var _failures: Array[String] = []


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("FAIL: " + msg)


func _init() -> void:
	_test_email_validator()
	_test_no_guest_placeholder_and_submit_validation()
	if _failures.is_empty():
		print("LOGIN_EMAIL_KEY_VALIDATION_OK")
		quit(0)
	else:
		print("LOGIN_EMAIL_KEY_VALIDATION_FAILED: %d" % _failures.size())
		quit(1)


func _test_email_validator() -> void:
	var bad_emails: Array[String] = [
		"",
		"   ",
		"player1",
		"guest_1",
		"not-an-email",
		"a@b",
		"@example.com",
		"a@.com",
		"a@b.",
		"a@b..com",
		"a b@example.com",
		"a@b@c.com",
		"a\n@example.com",
		"a\t@example.com",
	]
	for bad: String in bad_emails:
		_assert(not LoginScreen.is_valid_email(bad), "is_valid_email must reject: " + bad)

	var good_emails: Array[String] = [
		"player@example.com",
		"alice.bob+1@sub.domain.cn",
		"u1@test.local",
	]
	for good: String in good_emails:
		_assert(LoginScreen.is_valid_email(good), "is_valid_email must accept: " + good)


func _test_no_guest_placeholder_and_submit_validation() -> void:
	var ls: LoginScreen = LoginScreen.new()
	root.add_child(ls)

	_assert(not ("开发服可留空" in ls.key_edit.placeholder_text), "Key placeholder must not mention optional key")
	_assert(not ("player1" in ls.id_edit.placeholder_text), "Email placeholder must not suggest player1")
	_assert(ls.id_edit.text == "" or LoginScreen.is_valid_email(ls.id_edit.text), "Default identifier must be empty or valid email")

	var login_events: Array = []
	var tutorial_events: Array = []
	var _c1: int = ls.login_requested.connect(func(u: String, i: String, k: String) -> void:
		login_events.append([u, i, k])
	)
	var _c2: int = ls.tutorial_requested.connect(func(u: String, i: String, k: String) -> void:
		tutorial_events.append([u, i, k])
	)

	ls.url_edit.text = "ws://127.0.0.1:8005"

	# Empty email -> rejected
	ls.id_edit.text = ""
	ls.key_edit.text = "secret123"
	ls.submit_login()
	_assert(login_events.size() == 0, "Empty email must not emit login_requested")
	_assert(ls.status_lbl.text == "请输入有效的邮箱地址", "Empty email must show email error, got: " + ls.status_lbl.text)

	# Guest / non-email -> rejected
	ls.id_edit.text = "guest_123"
	ls.key_edit.text = "secret123"
	ls.submit_login()
	_assert(login_events.size() == 0, "Guest identifier must not emit login_requested")
	_assert(ls.status_lbl.text == "请输入有效的邮箱地址", "Guest identifier must show email error")

	# Invalid email format -> rejected on tutorial too
	ls.id_edit.text = "bad@domain"
	ls.key_edit.text = "secret123"
	ls.submit_tutorial()
	_assert(tutorial_events.size() == 0, "Invalid email must not emit tutorial_requested")
	_assert(ls.status_lbl.text == "请输入有效的邮箱地址", "Invalid email on tutorial must show email error")

	# Empty key -> rejected
	ls.id_edit.text = "alice@example.com"
	ls.key_edit.text = "   "
	ls.submit_login()
	_assert(login_events.size() == 0, "Empty key must not emit login_requested")
	_assert(ls.status_lbl.text == "请输入账号密钥", "Empty key must show key error, got: " + ls.status_lbl.text)

	# Valid email + non-empty key -> emits login_requested
	ls.id_edit.text = " alice@example.com "
	ls.key_edit.text = " my-key-123 "
	ls.submit_login()
	_assert(login_events.size() == 1, "Valid email + key must emit login_requested")
	if login_events.size() == 1:
		var ev: Array = login_events[0]
		_assert(ev[1] == "alice@example.com" and ev[2] == "my-key-123", "Trimmed email and key must be emitted")

	# Reset busy state and verify valid tutorial submit
	ls.set_login_busy(false)
	ls.submit_tutorial()
	_assert(tutorial_events.size() == 1, "Valid email + key must emit tutorial_requested")

	root.remove_child(ls)
	ls.free()
