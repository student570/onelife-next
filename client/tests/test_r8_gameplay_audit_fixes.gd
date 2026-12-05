extends SceneTree
## R8 gameplay audit client regression tests (GP-P0-1 unfinished vehicle rideable guard).


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		quit(1)


func _init() -> void:
	var chassis: Dictionary = {
		"id": 4647,
		"base_name": "Truck Chassis",
		"raw_description": "Truck Chassis",
		"rideable": true,
		"speed_mult": 1.0,
		"num_slots": 0,
		"blocks_walking": true,
	}
	var car_body: Dictionary = {
		"id": 4666,
		"base_name": "Red Sports Car Body",
		"raw_description": "Red Sports Car Body",
		"rideable": true,
		"speed_mult": 1.0,
		"num_slots": 0,
		"blocks_walking": true,
	}
	var parked_truck: Dictionary = {
		"id": 4654,
		"base_name": "Delivery Truck",
		"raw_description": "Delivery Truck",
		"rideable": true,
		"speed_mult": 1.0,
		"num_slots": 24,
		"blocks_walking": true,
	}
	var parked_car: Dictionary = {
		"id": 4659,
		"base_name": "Red Sports Car $30",
		"raw_description": "Red Sports Car $30",
		"rideable": true,
		"speed_mult": 1.0,
		"num_slots": 1,
		"blocks_walking": true,
	}
	var horse: Dictionary = {
		"id": 770,
		"base_name": "Riding Horse",
		"raw_description": "Riding Horse",
		"rideable": true,
		"speed_mult": 2.0,
		"num_slots": 0,
	}
	var driving_car: Dictionary = {
		"id": 4660,
		"base_name": "Red Sports Car $30",
		"raw_description": "Red Sports Car $30",
		"rideable": true,
		"speed_mult": 6.0,
		"num_slots": 1,
	}

	_assert(not MainItemHelpers.is_object_rideable(chassis), "Truck Chassis must not be rideable")
	_assert(not MainItemHelpers.is_object_rideable(car_body), "Sports Car Body must not be rideable")
	_assert(MainItemHelpers.is_object_rideable(parked_truck), "Parked Delivery Truck must be rideable")
	_assert(MainItemHelpers.is_object_rideable(parked_car), "Parked Sports Car must be rideable")
	_assert(MainItemHelpers.is_object_rideable(horse), "Riding Horse must be rideable")
	_assert(MainItemHelpers.is_object_rideable(driving_car), "Driving Sports Car must be rideable")

	print("PASS: test_r8_gameplay_audit_fixes (6/6 assertions)")
	quit(0)
