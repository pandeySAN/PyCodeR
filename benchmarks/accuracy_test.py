import sys
import os
import json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.cli import PyLintPro


test_cases = [
    {
        'name': 'Unused variable detection',
        'code': """
x = 5
y = 10
z = x
""",
        'expected_rule_ids': ['PY002'],
    },
    {
        'name': 'Dead code after return',
        'code': """
def foo():
    return 5
    x = 10
""",
        'expected_rule_ids': ['PY003'],
    },
    {
        'name': 'SQL injection (direct concatenation)',
        'code': """
user_id = "1"
cursor.execute("SELECT * FROM users WHERE id = " + user_id)
""",
        'expected_rule_ids': ['SEC001'],
    },
    {
        'name': 'None type error (branch-sensitive)',
        'code': """
x = None
y = x.upper()
""",
        'expected_rule_ids': ['TYPE001'],
    },
    {
        'name': 'Infinite loop',
        'code': """
while True:
    x = 5
""",
        'expected_rule_ids': ['PY007'],
    },
    {
        'name': 'Taint: input() to os.system()',
        'code': """
def get_input():
    return input('Enter command: ')

def execute():
    command = get_input()
    os.system(command)
""",
        'expected_rule_ids': ['SEC002'],
    },
    {
        'name': 'Branch-sensitive None: if/else merge',
        'code': """
def get_user(user_id):
    if user_id > 0:
        user = find_user(user_id)
    else:
        user = None
    return user.name
""",
        'expected_rule_ids': ['TYPE001'],
    },
]


def run_accuracy_tests():
    passed = 0
    failed = 0

    print("Running Accuracy Tests\n")
    print("=" * 60)

    for i, test in enumerate(test_cases):
        temp_file = f"test_case_{i}.py"

        with open(temp_file, 'w') as f:
            f.write(test['code'])

        try:
            analyzer = PyLintPro(temp_file, use_cache=False)
            issues = analyzer.analyze()

            rule_ids = [issue.get('rule_id') for issue in issues]

            found_expected = any(exp in rule_ids for exp in test['expected_rule_ids'])

            if found_expected:
                print(f"✓ PASS: {test['name']}")
                passed += 1
            else:
                print(f"✗ FAIL: {test['name']}")
                print(f"  Expected rule IDs: {test['expected_rule_ids']}")
                print(f"  Found rule IDs: {rule_ids}")
                failed += 1

        except Exception as e:
            print(f"✗ ERROR: {test['name']}")
            print(f"  {str(e)}")
            failed += 1

        finally:
            if os.path.exists(temp_file):
                os.remove(temp_file)

    print("=" * 60)
    print(f"\nResults: {passed} passed, {failed} failed")
    print(f"Accuracy: {passed / (passed + failed) * 100:.1f}%")

    return passed, failed


if __name__ == "__main__":
    run_accuracy_tests()
