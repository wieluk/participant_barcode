import logging
import os
import re
import secrets
import subprocess
from datetime import datetime

logger = logging.getLogger(__name__)

from barcode import Code128
from barcode.writer import ImageWriter

BIDS_LABEL_PATTERN = re.compile(r'^[A-Za-z0-9]+$')
STUDY_PREFIX_PATTERN = re.compile(r'^\d{3}$')
BARCODE_TEMPLATE_PATTERN = re.compile(r'(?:(?:\.\./)+)?barcodes/barcode_<<ID>>\.png')
ID_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'
BIDS_LABEL_LENGTH = 8
RANDOM_SUFFIX_LENGTH = 5


def normalize_study_prefix(study_prefix=None):
    """Validate the optional study prefix used for BIDS subject labels."""
    if study_prefix is None:
        return ''

    prefix = str(study_prefix).strip()
    if not prefix:
        return ''

    if not STUDY_PREFIX_PATTERN.fullmatch(prefix):
        raise ValueError('Study prefix must be exactly 3 digits (for example: 142).')

    return prefix


def normalize_subject_id(raw_code, study_prefix=None):
    """Return a BIDS-compatible subject ID like `sub-142g4fdt`."""
    prefix = normalize_study_prefix(study_prefix)
    original_value = str(raw_code or '').strip()
    if not original_value:
        raise ValueError('Empty ID found in input.')

    has_bids_prefix = original_value.lower().startswith('sub-')
    label = original_value[4:] if has_bids_prefix else original_value

    if not BIDS_LABEL_PATTERN.fullmatch(label):
        raise ValueError(
            f'Invalid subject ID "{original_value}". Use only letters and numbers in BIDS labels.'
        )

    if prefix:
        if has_bids_prefix and not label.startswith(prefix):
            raise ValueError(
                f'Subject ID "{original_value}" does not match study prefix {prefix}.'
            )
        if not label.startswith(prefix):
            label = f'{prefix}{label}'

    if len(label) != BIDS_LABEL_LENGTH:
        raise ValueError(
            f'Subject label "{label}" must be exactly {BIDS_LABEL_LENGTH} characters after `sub-`.'
        )

    return f'sub-{label}'


def prepare_subject_ids(raw_codes, study_prefix=None):
    """Normalize all incoming IDs to BIDS format and reject duplicates."""
    prefix = normalize_study_prefix(study_prefix)
    normalized_codes = []
    seen = set()
    duplicates = set()

    for code in raw_codes:
        normalized = normalize_subject_id(code, prefix)
        if normalized in seen:
            duplicates.add(normalized)
        seen.add(normalized)
        normalized_codes.append(normalized)

    if duplicates:
        duplicate_list = ', '.join(sorted(duplicates))
        raise ValueError(f'Duplicate IDs found after BIDS normalization: {duplicate_list}')

    return normalized_codes


def build_output_folder_name(study_prefix=None, timestamp=None):
    """Build a default output folder name, grouped by study when available."""
    prefix = normalize_study_prefix(study_prefix)
    timestamp = timestamp or datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'study_{prefix}_{timestamp}' if prefix else f'output_{timestamp}'


def generate_subject_ids(count, code_length=RANDOM_SUFFIX_LENGTH, study_prefix=None, existing_ids=None):
    """Create unique random BIDS subject IDs like `sub-142g4fdt`."""
    prefix = normalize_study_prefix(study_prefix)

    try:
        count = int(count)
        code_length = int(code_length)
    except (TypeError, ValueError) as exc:
        raise ValueError('ID count and code length must be integers.') from exc

    if count < 1:
        raise ValueError('Number of IDs to create must be at least 1.')
    if code_length != RANDOM_SUFFIX_LENGTH:
        raise ValueError(
            f'Random suffix length is fixed to {RANDOM_SUFFIX_LENGTH} characters so BIDS labels stay exactly {BIDS_LABEL_LENGTH} characters long.'
        )

    existing_ids = existing_ids or set()
    used_ids = set()
    for existing_id in existing_ids:
        try:
            used_ids.add(normalize_subject_id(existing_id, None))
        except ValueError:
            # Ignore legacy IDs from older runs that do not follow the new fixed-length rule.
            continue

    available_space = len(ID_ALPHABET) ** code_length
    if count > available_space:
        raise ValueError(
            f'Cannot safely create {count} unique IDs with only {code_length} random characters.'
        )

    generated_ids = []
    attempts = 0
    max_attempts = max(100, count * 20)

    while len(generated_ids) < count and attempts < max_attempts:
        suffix = ''.join(secrets.choice(ID_ALPHABET) for _ in range(code_length))
        subject_id = normalize_subject_id(suffix, prefix or None)
        attempts += 1

        if subject_id in used_ids:
            continue

        used_ids.add(subject_id)
        generated_ids.append(subject_id)

    if len(generated_ids) != count:
        raise ValueError(
            'Could not generate enough unique IDs. Increase the random code length and try again.'
        )

    return generated_ids


def render_tex_content(template, uid, template_path, barcode_path):
    """Render a LaTeX template for one subject with resolved image paths."""
    abs_barcode_path = os.path.abspath(barcode_path).replace('\\', '/')
    template_dir = os.path.dirname(os.path.abspath(template_path))
    subject_info_dir = os.path.abspath(os.path.join(template_dir, '..', '..')).replace('\\', '/')

    tex_content = BARCODE_TEMPLATE_PATTERN.sub(abs_barcode_path, template)
    tex_content = tex_content.replace('<<ID>>', uid)
    tex_content = tex_content.replace('../../psychologo.png', subject_info_dir + '/psychologo.png')
    tex_content = tex_content.replace('../../mrilab.png', subject_info_dir + '/mrilab.png')
    tex_content = tex_content.replace('../../unigrazlogo.png', subject_info_dir + '/unigrazlogo.png')

    return tex_content


def generate_pdfs(codes, template_path, output_dir, barcode_dir='barcodes'):
    """Generate PDFs for a list of BIDS subject IDs using a LaTeX template."""
    os.makedirs(barcode_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    template_path = os.path.abspath(template_path)
    if not os.path.exists(template_path):
        raise FileNotFoundError(f'Template not found: {template_path}')

    with open(template_path, 'r', encoding='utf-8') as f:
        template = f.read()

    template_dir = os.path.dirname(template_path)

    results = []
    for uid in codes:
        try:
            barcode_path = os.path.join(barcode_dir, f'barcode_{uid}.png')
            if not os.path.exists(barcode_path):
                barcode = Code128(uid, writer=ImageWriter())
                barcode.save(os.path.join(barcode_dir, f'barcode_{uid}'))

            tex_content = render_tex_content(template, uid, template_path, barcode_path)

            tex_filename = os.path.join(output_dir, f'{uid}.tex')
            with open(tex_filename, 'w', encoding='utf-8', newline='\n') as tex_file:
                tex_file.write(tex_content)

            env = os.environ.copy()
            sep = ';' if os.name == 'nt' else ':'
            existing_texinputs = env.get('TEXINPUTS', '')
            env['TEXINPUTS'] = f"{template_dir}{sep}.{sep}{existing_texinputs}"

            result = subprocess.run(
                [
                    'pdflatex',
                    '-interaction=nonstopmode',
                    '-output-directory', output_dir,
                    tex_filename,
                ],
                capture_output=True,
                env=env,
            )

            pdf_path = os.path.join(output_dir, f'{uid}.pdf')
            if not os.path.exists(pdf_path):
                stdout = result.stdout.decode('utf-8', errors='ignore') if result.stdout else ''
                stderr = result.stderr.decode('utf-8', errors='ignore') if result.stderr else ''
                full_output = stderr or stdout or ''
                error_lines = [l for l in full_output.splitlines() if l.startswith('!')]
                compile_output = '\n'.join(error_lines) if error_lines else full_output[-500:].strip()
                raise Exception(f'PDF not created: {compile_output or "unknown error"}')

            if result.stdout:
                logger.debug('pdflatex output for %s:\n%s', uid, result.stdout.decode('utf-8', errors='ignore'))
            logger.info('Generated PDF for %s', uid)
            results.append({'id': uid, 'status': 'success'})

            for ext in ['.aux', '.log', '.tex', '.out']:
                file_to_remove = os.path.join(output_dir, f'{uid}{ext}')
                if os.path.exists(file_to_remove):
                    os.remove(file_to_remove)
        except Exception as e:
            logger.error('Failed to generate PDF for %s: %s', uid, e)
            results.append({'id': uid, 'status': 'error', 'message': str(e)})

    return results
