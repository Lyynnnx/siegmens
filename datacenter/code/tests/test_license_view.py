import html
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from dashboard.license_view import render_license_html

LICENSE_MARKDOWN = (Path(__file__).resolve().parents[1] / "dashboard" / "LICENSE.md").read_text(encoding="utf-8")


class _VisibleText(HTMLParser):
    """Collects the text a reader sees, without tags and attributes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def words_of_html(markup):
    parser = _VisibleText()
    parser.feed(markup)
    return re.findall(r"[^\W_]+", " ".join(parser.parts))


def words_of_markdown(markdown):
    """The words of the Markdown, without link targets, which are not shown."""
    return re.findall(r"[^\W_]+", re.sub(r"\]\([^)]*\)", "]", markdown))


def visible_text(markup):
    """The text a reader sees: tags removed and entities such as &#x27; decoded."""
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


class TestRealLicense:

    def test_rendering_keeps_every_word_of_the_license_in_order(self):
        rendered = render_license_html(LICENSE_MARKDOWN)

        assert words_of_html(rendered) == words_of_markdown(LICENSE_MARKDOWN)

    def test_the_component_table_becomes_a_real_table(self):
        rendered = render_license_html(LICENSE_MARKDOWN)
        table_lines = [line for line in LICENSE_MARKDOWN.splitlines() if line.startswith("|")]

        assert rendered.count("<table>") == 1
        assert rendered.count("<th>") == 3
        assert rendered.count("<tr>") == len(table_lines) - 1  # the separator row is not a row
        assert "|" not in visible_text(rendered)  # no raw table syntax is left

    def test_headings_and_defined_terms_are_formatted(self):
        rendered = render_license_html(LICENSE_MARKDOWN)

        assert "<h3>License</h3>" in rendered
        assert "<h4>1. General</h4>" in rendered
        assert "<code>Challenge Material</code>" in rendered
        assert "<em>MUST</em>" in rendered
        assert "#" not in visible_text(rendered)  # no raw heading markers are left
        assert "`" not in visible_text(rendered)  # no raw code markers are left

    def test_web_links_open_in_a_new_tab_and_repository_paths_are_not_links(self):
        rendered = render_license_html(LICENSE_MARKDOWN)

        assert '<a href="https://www.rfc-editor.org/rfc/rfc2119" target="_blank" rel="noopener noreferrer">RFC 2119</a>' in rendered
        assert 'href="third_party_licenses' not in rendered
        assert '<span class="ref" title="third_party_licenses/coverage.py/LICENSE.txt">LICENSE</span>' in rendered


class TestSafety:

    def test_markup_in_the_text_is_shown_not_run(self):
        rendered = render_license_html("<script>alert(1)</script> & <b>bold</b>")

        assert rendered == "<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;</p>"

    @pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "//evil.example/x", "ftp://host/x"])
    def test_only_http_and_https_targets_become_links(self, url):
        rendered = render_license_html(f"[click]({url})")

        assert "<a " not in rendered
        assert "href" not in rendered
        assert ">click<" in rendered

    def test_quotes_in_a_link_target_cannot_break_out_of_the_attribute(self):
        rendered = render_license_html('[x](https://example.com/?a="><script>alert(1)</script>)')

        assert "<script" not in rendered
        assert '"><' not in rendered

    def test_markup_in_table_cells_is_escaped_too(self):
        rendered = render_license_html("| a | b |\n|---|---|\n| <i>x</i> | `<u>` |")

        assert "<i>" not in rendered
        assert "<u>" not in rendered
        assert "&lt;i&gt;x&lt;/i&gt;" in rendered


class TestFormatting:

    def test_consecutive_lines_form_one_paragraph(self):
        assert render_license_html("one\ntwo\n\nthree") == "<p>one two</p>\n<p>three</p>"

    def test_a_table_needs_its_separator_row(self):
        rendered = render_license_html("| a | b |\n| c | d |")

        assert "<table>" not in rendered
        assert words_of_html(rendered) == ["a", "b", "c", "d"]

    def test_text_after_a_table_starts_a_new_block(self):
        rendered = render_license_html("| a |\n|---|\n| b |\n\nafter")

        assert rendered.endswith("</table></div>\n<p>after</p>")

    def test_emphasis_inside_a_word_is_left_alone(self):
        assert render_license_html("snake_case_name and _real_") == "<p>snake_case_name and <em>real</em></p>"

    def test_unsupported_syntax_is_kept_as_plain_text(self):
        rendered = render_license_html("- an item\n1. another")

        assert words_of_html(rendered) == ["an", "item", "1", "another"]
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=cd14e437480c6951cb890eda8b1a553c0266634fc80f41a382a4748d5410824e74ef25685de3aadad1a2cfcda4319ef30b994267ebf13722c74fbde4da2c194f sig=IznG4g2v2ghWmNSRpQ3gcZnJtucWhpE9jsD1dHD0t2M6tJO5URiCFtQRwVw44Z0bM3WcIYSmUT1qjfwbTNXcg9ExEfA+JIO9zBYRLm1huGzFfXr72dXUFOKNL5BckzWVAJ5+S4AmViSHsawSpZArEz+xg7HuAmWXUw9AFbJfEu3+YYNGywLXN3IWPTAgzIOKrKf7QgiCwDM3rSOnxADj4fPfUotV+lXmx/16omI+ORQriRvKugrI9xbHm88MtoPAzPTZsH5xbC8GRN7NDLqLGueTNWa+OPJt0eQtGodcAznf8KGTwvMi1ytrOiiNT8r1Y+/u2ZctS4xnvZXT4Q95lrpW40fFWGxLrT9J415qS4OX+rbatepJu06uMMtvUdH9fD69sgqk56/GtcqEOnAyZnvxy6X9MqFBCQEVVQc5CrKini7hqItDIC8fyr9ZYSaKYsepURbpAczlhrVURKEggnumi44RYlnnLOFW8kyXpr+cnyIvFw/Z2sXgOb1N7jDVg1Bfr0Ra/w2DtboJns3DTe6q8fv+ZSJvAP+jG9+XIa0UW3ja/yV/6k7/dZG+iUj7PfZcTDrpEwtrjIujdftW3dvpBDDcP5FsDM/pdVN2NYcnvglPNVaiDXEcjwMht9vKgUDSWZ38AhxdmtILl9GKQzfBEWQcusZm+5+dQ+mZwm7lNC0xl9AsSlig6106KUTl87WSZ2hESizjl5GHfXSNf9pcx1yWQSm2UvAKkX0I9YpBJtxK/srvYBx6v7MZNM70ZnyDf7hTihvP8POq6l1wLIrMGbZ9Yq300nOtSv04my/ge0T3LuxMs5ieJ+0PbD5UY9sqC5nybhDDEZqiQMK7T6Ii4NtBo3JPWUOcwIiTi5Zn2cRhRDybe5pIT0IrV8G+p2pDOWu/KfVRiH42fTrKxQEL7Su0jot1l+Wtd0w9z20Oa1CRYfDs38ZPVXRmvlf7scG1g5zaAOUF77FtfVMi8YMeM4jCwjBfUa+LKNZCIq/BarZtv8BYqe+y3HqWqwjYVr1WpM6LX/mBiZS8QUHpB45HcWCpCx6Uy58hrNYXBSiL/2UDmxK6fuZtqvQkqLJQxsdvU6vJvcQUpCfEdmh5iD3SbuBy9UYQxbh9DzO7BnhM/pDg+o5SfjFZYdn8yzdXjDXRp44YtmGP5l3IDxnyqFq0xMUjvd5TMquT6VxoPXKkoFg/yDcl8jSCuqFPU5P+aj9Bo+kQLArveBvNeJGoosLoiH2MQMvSbrBibtUzw2+UGM+2XhuHaE9XgytMagvzcV1TyX/9Hs55jNwJE3gW21Vzg5n3QVEXccEo4+6zRoIdpjlu0FQJ6rE22NdNpFEtfRYdfuG158/u0J5zqrf1Kw==
