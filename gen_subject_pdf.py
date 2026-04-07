import argparse
import os
import sys

from pdf_generator import (
    RANDOM_SUFFIX_LENGTH,
    build_output_folder_name,
    generate_pdfs,
    generate_subject_ids,
    prepare_subject_ids,
)


def get_builtin_templates(subject_info_dir):
    """Return bundled templates grouped by language."""
    latex_dir = os.path.join(subject_info_dir, 'latex')
    templates = {}

    if os.path.exists(latex_dir):
        for language in sorted(os.listdir(latex_dir)):
            language_dir = os.path.join(latex_dir, language)
            if os.path.isdir(language_dir):
                template_files = sorted(
                    file_name for file_name in os.listdir(language_dir) if file_name.endswith('.tex')
                )
                if template_files:
                    templates[language] = template_files

    return templates


def print_templates(templates):
    """Print available bundled templates in a readable form."""
    print('Available bundled templates:')
    for language, template_files in templates.items():
        print(f'  {language}:')
        for template_name in template_files:
            print(f'    - {template_name}')


def resolve_template_path(args, subject_info_dir):
    """Resolve either a custom template path or a bundled template choice."""
    if args.template_path:
        template_path = os.path.abspath(args.template_path)
        if not template_path.lower().endswith('.tex'):
            raise ValueError('Custom template must be a .tex file.')
        if not os.path.exists(template_path):
            raise FileNotFoundError(f'Template not found: {template_path}')
        return template_path

    templates = get_builtin_templates(subject_info_dir)
    if args.list_templates:
        print_templates(templates)
        return None

    available_templates = templates.get(args.language, [])
    if args.template not in available_templates:
        raise ValueError(
            f'Template "{args.template}" not found for language "{args.language}". '
            'Use --list-templates to see available options or provide --template-path.'
        )

    return os.path.join(subject_info_dir, 'latex', args.language, args.template)


def load_codes(codes_file):
    """Load one code or suffix per line from a UTF-8 text file."""
    with open(codes_file, 'r', encoding='utf-8-sig') as file_handle:
        return [line.strip() for line in file_handle if line.strip()]


def parse_args(argv=None):
    """Parse command-line arguments for the participant PDF generator CLI."""
    parser = argparse.ArgumentParser(
        description='Generate participant PDFs with BIDS-style subject IDs and Code128 barcodes.'
    )
    parser.add_argument(
        '--codes-file',
        default='barcode_list.txt',
        help='Text file with one subject ID or random suffix per line (default: barcode_list.txt)',
    )
    parser.add_argument(
        '--study-prefix',
        help='Optional 3-digit study prefix to normalize IDs to BIDS format, e.g. 142 -> sub-142g4fdt',
    )
    parser.add_argument(
        '--language',
        default='en',
        help='Bundled template language (default: en)',
    )
    parser.add_argument(
        '--template',
        default='subject_info.tex',
        help='Bundled template filename (default: subject_info.tex)',
    )
    parser.add_argument(
        '--template-path',
        help='Path to a custom .tex template outside the bundled subject_info directory',
    )
    parser.add_argument(
        '--output-dir',
        help='Output directory for generated PDFs (default: generated_pdfs/<auto-name>)',
    )
    parser.add_argument(
        '--barcode-dir',
        default='barcodes',
        help='Directory for generated barcode PNGs (default: barcodes)',
    )
    parser.add_argument(
        '--generate-count',
        type=int,
        help='Auto-create this many new subject IDs instead of reading them from a text file',
    )
    parser.add_argument(
        '--code-length',
        type=int,
        default=RANDOM_SUFFIX_LENGTH,
        help=f'Random suffix length excluding the study prefix when using --generate-count (fixed: {RANDOM_SUFFIX_LENGTH})',
    )
    parser.add_argument(
        '--list-templates',
        action='store_true',
        help='List bundled templates and exit',
    )
    return parser.parse_args(argv)


def main(argv=None):
    """CLI entrypoint."""
    args = parse_args(argv)
    project_root = os.path.abspath(os.path.dirname(__file__))
    subject_info_dir = os.path.join(project_root, 'subject_info')

    try:
        template_path = resolve_template_path(args, subject_info_dir)
        if args.list_templates:
            return 0

        if args.generate_count:
            codes = generate_subject_ids(
                count=args.generate_count,
                code_length=args.code_length,
                study_prefix=args.study_prefix,
            )
            source_message = f'Auto-generated {len(codes)} subject IDs.'
        else:
            codes_file = os.path.abspath(args.codes_file)
            if not os.path.exists(codes_file):
                raise FileNotFoundError(f'Codes file not found: {codes_file}')

            raw_codes = load_codes(codes_file)
            if not raw_codes:
                raise ValueError('The codes file is empty.')

            codes = prepare_subject_ids(raw_codes, args.study_prefix)
            source_message = f'Normalized {len(codes)} subject IDs from {codes_file}.'

        output_dir = args.output_dir or os.path.join(
            project_root,
            'generated_pdfs',
            build_output_folder_name(args.study_prefix),
        )

        print(f'Using template: {template_path}')
        print(f'Writing PDFs to: {output_dir}')
        print(source_message)

        results = generate_pdfs(
            codes,
            template_path,
            output_dir,
            barcode_dir=os.path.join(project_root, args.barcode_dir),
        )

        failures = [result for result in results if result['status'] != 'success']
        for result in results:
            if result['status'] == 'success':
                print(f'✓ {result["id"]}')
            else:
                print(f'✗ {result["id"]}: {result.get("message", "Unknown error")}')

        return 1 if failures else 0
    except Exception as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())