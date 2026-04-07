import unittest

from pdf_generator import (
    build_output_folder_name,
    generate_subject_ids,
    prepare_subject_ids,
    render_tex_content,
)


class BidsHelperTests(unittest.TestCase):
    def test_applies_study_prefix_to_random_suffix(self):
        self.assertEqual(
            prepare_subject_ids(["g4fdt"], study_prefix="142"),
            ["sub-142g4fdt"],
        )

    def test_preserves_existing_bids_id(self):
        self.assertEqual(
            prepare_subject_ids(["sub-142g4fdt"], study_prefix="142"),
            ["sub-142g4fdt"],
        )

    def test_groups_output_by_study_prefix(self):
        folder_name = build_output_folder_name("142", timestamp="20260407_101500")
        self.assertEqual(folder_name, "study_142_20260407_101500")

    def test_rejects_invalid_study_prefix(self):
        with self.assertRaises(ValueError):
            prepare_subject_ids(["g4fdt"], study_prefix="14")

    def test_generates_unique_bids_ids_with_requested_length(self):
        ids = generate_subject_ids(count=5, code_length=5, study_prefix="142")

        self.assertEqual(len(ids), 5)
        self.assertEqual(len(set(ids)), 5)
        self.assertTrue(all(subject_id.startswith("sub-142") for subject_id in ids))
        self.assertTrue(all(len(subject_id) == len("sub-") + 3 + 5 for subject_id in ids))

    def test_generator_avoids_existing_ids(self):
        ids = generate_subject_ids(
            count=3,
            code_length=5,
            study_prefix="142",
            existing_ids={"sub-142abcd1"},
        )

        self.assertNotIn("sub-142abcd", ids)

    def test_rendered_tex_uses_resolved_barcode_path(self):
        template = r"""
        \\includegraphics[height=1.5cm]{../../barcodes/barcode_<<ID>>.png}
        \\texttt{<<ID>>}
        """

        rendered = render_tex_content(
            template,
            uid="sub-142e2937",
            template_path="/tmp/example/subject_info/latex/de/subject_info.tex",
            barcode_path="/tmp/project/barcodes/barcode_sub-142e2937.png",
        )

        self.assertIn("/tmp/project/barcodes/barcode_sub-142e2937.png", rendered)
        self.assertIn(r"\\texttt{sub-142e2937}", rendered)
        self.assertNotIn("<<ID>>", rendered)

    def test_rejects_subject_ids_longer_than_8_characters(self):
        with self.assertRaises(ValueError):
            prepare_subject_ids(["sub-142abcdef"], study_prefix="142")

    def test_generator_returns_exactly_8_character_labels(self):
        ids = generate_subject_ids(count=4, code_length=5, study_prefix="142")
        self.assertTrue(all(len(subject_id.removeprefix("sub-")) == 8 for subject_id in ids))

    def test_generator_ignores_legacy_short_existing_ids(self):
        ids = generate_subject_ids(count=2, study_prefix="112", existing_ids={"sub-ffff"})
        self.assertEqual(len(ids), 2)


if __name__ == "__main__":
    unittest.main()
