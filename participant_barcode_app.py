import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import webbrowser

from flask import Flask, jsonify, render_template, request, send_file
from waitress import serve

# Add root directory to path to import pdf_generator
if hasattr(sys, '_MEIPASS'):
    sys.path.append(sys._MEIPASS)
else:
    sys.path.append(os.path.abspath(os.path.dirname(__file__)))

from pdf_generator import (
    RANDOM_SUFFIX_LENGTH,
    build_output_folder_name,
    generate_pdfs,
    generate_subject_ids,
    prepare_subject_ids,
)

logging.basicConfig(
    stream=sys.stdout,
    level=os.environ.get('LOG_LEVEL', 'INFO').upper(),
    format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    datefmt='%Y-%m-%dT%H:%M:%S',
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
FOLDER_NAME_PATTERN = re.compile(r'^[A-Za-z0-9._-]+$')


FORCE_DOWNLOAD = bool(os.environ.get('FORCE_DOWNLOAD'))


@app.context_processor
def inject_docker_mode():
    return {'docker_mode': bool(os.environ.get('NO_BROWSER')), 'force_download': FORCE_DOWNLOAD}


def get_resource_path(relative_path):
    """Get absolute path to a bundled or local resource."""
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(os.path.dirname(__file__))
    return os.path.join(base_path, relative_path)


if hasattr(sys, '_MEIPASS'):
    app.template_folder = os.path.join(sys._MEIPASS, 'templates')
    app.static_folder = os.path.join(sys._MEIPASS, 'static')


@app.route('/')
def index():
    """Render the main UI with bundled templates and existing output folders."""
    base_dir = get_resource_path('subject_info')
    latex_dir = os.path.join(base_dir, 'latex')

    languages = {}
    if os.path.exists(latex_dir):
        for lang_folder in sorted(os.listdir(latex_dir)):
            lang_path = os.path.join(latex_dir, lang_folder)
            if os.path.isdir(lang_path):
                templates = sorted(f for f in os.listdir(lang_path) if f.endswith('.tex'))
                if templates:
                    languages[lang_folder] = templates

    output_base = os.path.join(os.getcwd(), 'generated_pdfs')
    os.makedirs(output_base, exist_ok=True)
    output_folders = sorted(
        f for f in os.listdir(output_base) if os.path.isdir(os.path.join(output_base, f))
    )

    return render_template('index.html', languages=languages, output_folders=output_folders)


def collect_known_subject_ids(working_dir):
    """Collect subject IDs already represented in generated PDFs or barcode images."""
    known_ids = set()

    barcode_dir = os.path.join(working_dir, 'barcodes')
    if os.path.isdir(barcode_dir):
        for file_name in os.listdir(barcode_dir):
            if file_name.startswith('barcode_sub-') and file_name.endswith('.png'):
                known_ids.add(file_name[len('barcode_'):-4])

    output_dir = os.path.join(working_dir, 'generated_pdfs')
    if os.path.isdir(output_dir):
        for root, _, files in os.walk(output_dir):
            for file_name in files:
                if file_name.startswith('sub-') and file_name.endswith('.pdf'):
                    known_ids.add(os.path.splitext(file_name)[0])

    return known_ids


@app.route('/generate_ids', methods=['POST'])
def generate_ids_route():
    """Auto-create unique BIDS subject IDs using the optional study prefix."""
    payload = request.get_json(silent=True) or {}
    study_prefix = str(payload.get('study_prefix', '')).strip()
    count = payload.get('count', 10)
    code_length = RANDOM_SUFFIX_LENGTH
    existing_codes = payload.get('existing_codes', [])

    if not study_prefix:
        return jsonify(success=False, message='Please enter a 3-digit study prefix before auto-creating IDs.')

    existing_ids = collect_known_subject_ids(os.getcwd())
    if isinstance(existing_codes, list):
        for code in existing_codes:
            try:
                existing_ids.update(prepare_subject_ids([code], study_prefix or None))
            except ValueError:
                continue

    try:
        ids = generate_subject_ids(
            count=count,
            code_length=code_length,
            study_prefix=study_prefix or None,
            existing_ids=existing_ids,
        )
        return jsonify(success=True, ids=ids)
    except ValueError as exc:
        return jsonify(success=False, message=str(exc))


@app.route('/generate', methods=['POST'])
def generate():
    """Generate PDFs from entered IDs or uploaded lists, normalized to BIDS subject labels."""
    data = request.form
    language = data.get('language', 'en')
    template_name = data.get('template')
    study_prefix = data.get('study_prefix', '').strip()
    barcode_input = data.get('barcodes', '')
    barcode_file = request.files.get('barcode_file')
    template_file = request.files.get('template_file')
    output_folder_name = data.get('output_folder', '').strip()
    just_download = FORCE_DOWNLOAD or data.get('just_download') == 'true'

    try:
        raw_codes = []
        if barcode_file and barcode_file.filename:
            content = barcode_file.read().decode('utf-8-sig')
            raw_codes.extend(line.strip() for line in content.splitlines() if line.strip())
        if barcode_input:
            raw_codes.extend(line.strip() for line in barcode_input.splitlines() if line.strip())

        if not raw_codes:
            return jsonify(success=False, message='No barcodes or subject IDs provided.')

        codes = prepare_subject_ids(raw_codes, study_prefix or None)
    except ValueError as exc:
        return jsonify(success=False, message=str(exc))

    if not output_folder_name and not just_download:
        output_folder_name = build_output_folder_name(study_prefix or None)

    base_dir = get_resource_path('subject_info')
    working_dir = os.getcwd()
    temp_template_dir = None
    output_dir = None

    try:
        if template_file and template_file.filename:
            filename = os.path.basename(template_file.filename)
            if not filename.lower().endswith('.tex'):
                return jsonify(success=False, message='Custom template must be a .tex file.')

            temp_template_dir = tempfile.mkdtemp(prefix='template_', dir=working_dir)
            template_path = os.path.join(temp_template_dir, filename)
            template_file.save(template_path)
        else:
            if not template_name:
                return jsonify(success=False, message='No template selected.')
            template_path = os.path.join(base_dir, 'latex', language, template_name)

        if not os.path.exists(template_path):
            return jsonify(success=False, message=f'Template not found: {os.path.basename(template_path)}')

        if just_download:
            output_dir = tempfile.mkdtemp(prefix='pdf_output_', dir=working_dir)
        else:
            output_dir = os.path.join(working_dir, 'generated_pdfs', output_folder_name)

        logger.info(
            'Generating PDFs for %d subject(s), template=%s',
            len(codes),
            os.path.basename(template_path),
        )
        results = generate_pdfs(
            codes,
            template_path,
            output_dir,
            barcode_dir=os.path.join(working_dir, 'barcodes'),
        )
        ok = sum(1 for r in results if r['status'] == 'success')
        failed = len(results) - ok
        logger.info('PDF generation done: %d succeeded, %d failed', ok, failed)

        if just_download:
            archive_base = os.path.join(
                working_dir,
                'generated_pdfs',
                build_output_folder_name(study_prefix or None),
            )
            os.makedirs(os.path.dirname(archive_base), exist_ok=True)
            shutil.make_archive(archive_base, 'zip', output_dir)
            return send_file(
                f'{archive_base}.zip',
                as_attachment=True,
                download_name=f'{os.path.basename(archive_base)}.zip',
            )

        return jsonify(
            success=True,
            results=results,
            normalized_codes=codes,
            output_folder=output_folder_name,
        )
    finally:
        if temp_template_dir:
            shutil.rmtree(temp_template_dir, ignore_errors=True)
        if just_download and output_dir and os.path.isdir(output_dir):
            shutil.rmtree(output_dir, ignore_errors=True)


@app.route('/create_folder', methods=['POST'])
def create_folder():
    """Create a named output folder for storing study-specific PDF batches."""
    payload = request.get_json(silent=True) or {}
    folder_name = str(payload.get('name', '')).strip()
    if not folder_name:
        return jsonify(success=False, message='No folder name provided.')
    if not FOLDER_NAME_PATTERN.fullmatch(folder_name):
        return jsonify(
            success=False,
            message='Folder name may only contain letters, numbers, dots, dashes, and underscores.',
        )

    output_base = os.path.join(os.getcwd(), 'generated_pdfs')
    new_folder_path = os.path.join(output_base, folder_name)

    try:
        os.makedirs(new_folder_path, exist_ok=True)
        return jsonify(success=True)
    except Exception as e:
        return jsonify(success=False, message=str(e))


@app.route('/shutdown', methods=['POST'])
def shutdown():
    """Shutdown the Flask server after a short delay to allow the response to send."""
    logger.info('Shutdown requested')

    def kill_server():
        threading.Timer(0.5, lambda: os._exit(0)).start()

    kill_server()
    return jsonify(success=True)


def find_free_port(host='127.0.0.1'):
    """Find a free port on the specified host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def open_browser(url):
    """Wait for the server to start and then open the browser."""
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()


if __name__ == '__main__':
    host = os.environ.get('HOST', '127.0.0.1')
    port = int(os.environ.get('PORT', '5001'))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex((host, port)) == 0:
            logger.warning('Port %d is in use, finding a free port...', port)
            port = find_free_port(host)

    url = f'http://{host}:{port}'
    display_url = f'http://localhost:{port}' if host == '0.0.0.0' else url
    logger.info('Starting server at %s', display_url)

    if not os.environ.get('NO_BROWSER'):
        open_browser(url)

    try:
        serve(app, host=host, port=port)
    except KeyboardInterrupt:
        logger.info('Server stopped')
        sys.exit(0)
    except Exception as e:
        logger.error('Error starting server: %s', e)
        sys.exit(1)
