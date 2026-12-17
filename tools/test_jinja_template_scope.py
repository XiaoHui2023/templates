import unittest

from check_jinja_template_scope import violations


class TemplateScopeTest(unittest.TestCase):
    def test_capabilities_and_portable_data(self):
        source = r"""
{# /Users/sample/notes.md #}
{% if supports_divider and divisor == 128 %}
#include "protocol/divider.h"
{% endif %}
const char *label = "{{ project_name }}";
const char *path = "{{ config.input_path }}";
const char *message = "status:\nready";
"""
        self.assertEqual(violations(source), set())

    def test_local_user_directory_in_output(self):
        source = 'skip\n#include "C:/Users/sample/registers.h"'
        self.assertEqual(violations(source), {(2, "local user directory")})

    def test_local_user_directory_in_expression(self):
        self.assertEqual(violations("{{ '/home/sample/registers.h' }}"), {(1, "local user directory")})

    def test_selection_by_consumer_identity(self):
        cases = {
            "{% if project_name == 'sample' %}write{% endif %}": "project_name",
            "{{ 1 if config['testcase_name'] else 0 }}": "testcase_name",
            "{% for item in items if item.customer_id %}{{ item }}{% endfor %}": "customer_id",
            "{% set special = config.workspace_name in enabled %}": "workspace_name",
        }
        for source, name in cases.items():
            with self.subTest(source=source):
                self.assertEqual(violations(source), {
                    (1, f"selection by consumer identity ({name}); use a capability or a typed input"),
                })


if __name__ == "__main__":
    unittest.main()
