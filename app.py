
import os
import subprocess
from datetime import timedelta
import uuid

# --- Flask Imports ---
from flask import Flask, request, render_template, redirect, url_for, send_file, session
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

try:
    import whisper
    WHISPER_AVAILABLE = True
except ImportError:
    WHISPER_AVAILABLE = False
    print("Warning: The 'whisper' library is not installed. Transcription functionality will be disabled.")
    
# ASS file header with styling information (from original script)
ass_header = """[Script Info]
Title: Whisper Generated Subtitles
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,Roboto,28,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,2,20,20,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# --- Flask App Configuration ---
app = Flask(__name__)
load_dotenv()
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'a_very_secret_key')

# Define upload and results directories
UPLOAD_FOLDER = 'uploads'
RESULTS_FOLDER = 'results'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(RESULTS_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['RESULTS_FOLDER'] = RESULTS_FOLDER

# Allowed file extensions for video uploads
ALLOWED_EXTENSIONS = {'mp4', 'mov', 'avi', 'mkv'}

def allowed_file(filename):
    """Checks if a file has an allowed extension."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# --- Transcription Functions (Adapted from original script) ---
def extract_audio(video_path, audio_path):
    """Extract audio from video using ffmpeg."""
    command = [
        'ffmpeg',
        '-i', video_path,
        '-vn', '-acodec', 'pcm_s16le',
        '-ar', '16000', '-ac', '1',
        '-y', audio_path
    ]
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def transcribe_with_whisper(audio_path, model_size="base"):
    """Transcribe audio with Whisper and return segments with word timestamps."""
    if not WHISPER_AVAILABLE:
        raise ImportError("Whisper library is not installed.")
        
    model = whisper.load_model(model_size)
    result = model.transcribe(audio_path, word_timestamps=True)
    return result["segments"]

def format_timestamp(seconds):
    """Convert seconds to SRT timestamp format (HH:MM:SS,mmm)."""
    td = timedelta(seconds=seconds)
    hours, remainder = divmod(td.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    milliseconds = td.microseconds // 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"

def format_time_ass(seconds):
    """Convert seconds to ASS timestamp format (H:MM:SS.cc)."""
    total_cs = int(round(seconds * 100))
    cs = total_cs % 100
    s = (total_cs // 100) % 60
    m = (total_cs // 6000) % 60
    h = total_cs // 360000
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

def save_as_srt(segments, output_path):
    """Save transcription as SRT file with timestamps."""
    with open(output_path, 'w') as f:
        for i, segment in enumerate(segments, start=1):
            start = format_timestamp(segment['start'])
            end = format_timestamp(segment['end'])
            text = segment['text'].strip()
            f.write(f"{i}\n")
            f.write(f"{start} --> {end}\n")
            f.write(f"{text}\n\n")

def save_as_txt(segments, output_path):
    """Save transcription as simple text file with timestamps."""
    with open(output_path, 'w') as f:
        for segment in segments:
            start = str(timedelta(seconds=segment['start']))
            text = segment['text'].strip()
            f.write(f"[{start}] {text}\n")

def generate_ass_file(segments, output_path):
    """
    Generate ASS file with karaoke-style subtitles.
    This version splits long segments into smaller lines.
    """
    MAX_WORDS_PER_LINE = 6

    with open(output_path, 'w') as f:
        f.write(ass_header)
        for i, segment in enumerate(segments):
            if 'words' in segment and segment['words']:
                all_words = segment['words']
                # Split the words into chunks of MAX_WORDS_PER_LINE
                for j in range(0, len(all_words), MAX_WORDS_PER_LINE):
                    line_words = all_words[j:j + MAX_WORDS_PER_LINE]
                    
                    # Get the start time from the first word and end time from the last
                    start_time = line_words[0]['start']
                    end_time = line_words[-1]['end']
                    
                    # Create the karaoke text for the line
                    karaoke_text = ""
                    for word in line_words:
                        duration = int((word['end'] - word['start']) * 100)
                        # Sanitize the word to prevent ASS file formatting issues
                        sanitized_word = word['word'].replace('\\', '\\\\').replace('{', '\\{').replace('}', '\\}')
                        karaoke_text += f"{{\\K{duration}}}{sanitized_word}"
                    
                    # Format times and write the dialogue line
                    start_ass = format_time_ass(start_time)
                    end_ass = format_time_ass(end_time)
                    f.write(f"Dialogue: 0,{start_ass},{end_ass},Karaoke,,0,0,0,,{karaoke_text}\\N\n")
            else:
                # Handle cases with no words (e.g., silence)
                start = segment['start']
                end = segment['end']
                text = segment['text'].strip()
                start_ass = format_time_ass(start)
                end_ass = format_time_ass(end)
                f.write(f"Dialogue: 0,{start_ass},{end_ass},Karaoke,,0,0,0,,{text}\\N\n")

def burn_subtitles(video_path, ass_path, output_path):
    """Burn ASS subtitles into video using ffmpeg."""
    # Convert the file path to use forward slashes for better cross-platform compatibility
    # with the ffmpeg subtitles filter.
    ass_path_unix_style = ass_path.replace('\\', '/')
    command = [
        'ffmpeg',
        '-i', video_path,
        '-vf', f"subtitles={ass_path_unix_style}",
        '-c:a', 'copy',
        '-y', output_path
    ]
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def transcribe_video_app(video_path, output_prefix, model_size="medium", burn_subs=True):
    """
    Main transcription logic adapted for the Flask app.
    It returns a dictionary of file paths for the results.
    """
    try:
        audio_path = f"temp_audio_{output_prefix}.wav"
        extract_audio(video_path, audio_path)

        segments = transcribe_with_whisper(audio_path, model_size)

        txt_path = os.path.join(app.config['RESULTS_FOLDER'], f"{output_prefix}.txt")
        srt_path = os.path.join(app.config['RESULTS_FOLDER'], f"{output_prefix}.srt")
        save_as_txt(segments, txt_path)
        save_as_srt(segments, srt_path)
        
        output_video_path = None
        if burn_subs:
            ass_path = os.path.join(app.config['RESULTS_FOLDER'], f"{output_prefix}.ass")
            generate_ass_file(segments, ass_path)
            output_video_path = os.path.join(app.config['RESULTS_FOLDER'], f"{output_prefix}_subtitled.mp4")
            burn_subtitles(video_path, ass_path, output_video_path)

        # Cleanup temporary audio file
        os.remove(audio_path)
        
        return {
            'txt': txt_path,
            'srt': srt_path,
            'video': output_video_path
        }
    except Exception as e:
        print(f"An error occurred during transcription: {e}")
        return {'error': str(e)}
    finally:
        # Cleanup uploaded video file
        if os.path.exists(video_path):
            os.remove(video_path)

# --- Flask Routes ---
@app.route('/', methods=['GET'])
def index():
    """Renders the main upload form page."""
    return render_template('index.html')

@app.route('/transcribe', methods=['POST'])
def transcribe():
    """Handles the file upload and transcription process."""
    if 'video' not in request.files or request.files['video'].filename == '':
        return redirect(url_for('index'))

    video_file = request.files['video']
    if video_file and allowed_file(video_file.filename):
        filename = secure_filename(video_file.filename)
        unique_prefix = str(uuid.uuid4())
        upload_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{unique_prefix}_{filename}")
        video_file.save(upload_path)

        # Store the unique prefix in the session to link results to the user
        session['unique_prefix'] = unique_prefix

        # Run transcription in a separate process or thread for production apps
        # For this example, we'll run it synchronously.
        results = transcribe_video_app(upload_path, unique_prefix)

        if 'error' in results:
            return render_template('results.html', error=results['error'])
        
        # Store results paths in session for download route
        session['results'] = {
            'txt': os.path.basename(results['txt']),
            'srt': os.path.basename(results['srt']),
            'video': os.path.basename(results['video']) if results['video'] else None
        }

        return redirect(url_for('results_page'))

    return "Invalid file type", 400

@app.route('/results')
def results_page():
    """Renders the results page with download links."""
    results = session.get('results')
    if not results:
        return redirect(url_for('index'))
    return render_template('results.html', results=results)

@app.route('/download/<filename>')
def download_file(filename):
    """Serves the transcribed files for download."""
    # Ensure the user is only downloading files they created
    prefix = session.get('unique_prefix')
    if not prefix or not filename.startswith(prefix):
        return "Unauthorized access", 403
        
    file_path = os.path.join(app.config['RESULTS_FOLDER'], filename)
    if os.path.exists(file_path):
        return send_file(file_path, as_attachment=True)
    return "File not found", 404

if __name__ == '__main__':
    app.run(debug=True)
