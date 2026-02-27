import streamlit as st
import re
import xml.etree.ElementTree as ET
from xml.dom import minidom
import io
import zipfile

# --- THE SMART TEXT SPLITTER ---
def split_pasted_text(raw_text):
    workouts = {}
    lines = raw_text.split('\n')
    
    current_name = "Untitled_Workout"
    current_blocks = []
    
    for line in lines:
        clean_line = line.strip()
        if not clean_line:
            continue
            
        if clean_line == "Workout Details":
            if current_blocks:
                new_title = current_blocks.pop()
                if current_blocks and current_name != "Untitled_Workout":
                    workouts[current_name] = '\n'.join(current_blocks)
                current_name = new_title
                current_blocks = [] 
            continue
            
        current_blocks.append(clean_line)
        
    if current_blocks and current_name != "Untitled_Workout":
        workouts[current_name] = '\n'.join(current_blocks)
        
    return workouts

# --- THE PARSER FUNCTION ---
def parse_workout(text, ftp):
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    blocks = []
    
    current_repeat = 1
    in_repeat_block = False
    repeat_queue = []
    current_block_type = None
    
    def flush_repeat_queue():
        nonlocal in_repeat_block, current_repeat, repeat_queue, blocks
        if not repeat_queue:
            in_repeat_block = False
            current_repeat = 1
            return
            
        if len(repeat_queue) == 2:
            block_data = {
                'zwo_type': 'IntervalsT',
                'repeat': current_repeat,
                'on_duration': repeat_queue[0]['duration'],
                'off_duration': repeat_queue[1]['duration'],
                'on_power': repeat_queue[0]['power_mid'],
                'off_power': repeat_queue[1]['power_mid']
            }
            # Attach High/Low cadence to On/Off blocks
            if 'cadence' in repeat_queue[0]:
                block_data['on_cadence'] = repeat_queue[0]['cadence']
                block_data['on_cadence_low'] = repeat_queue[0]['cadence_low']
                block_data['on_cadence_high'] = repeat_queue[0]['cadence_high']
            if 'cadence' in repeat_queue[1]:
                block_data['off_cadence'] = repeat_queue[1]['cadence']
                block_data['off_cadence_low'] = repeat_queue[1]['cadence_low']
                block_data['off_cadence_high'] = repeat_queue[1]['cadence_high']
            blocks.append(block_data)
        else:
            for _ in range(current_repeat):
                for q in repeat_queue:
                    new_block = {
                        'zwo_type': 'SteadyState',
                        'duration': q['duration'],
                        'power': q['power_mid']
                    }
                    if 'cadence' in q:
                        new_block['cadence'] = q['cadence']
                        new_block['cadence_low'] = q['cadence_low']
                        new_block['cadence_high'] = q['cadence_high']
                    blocks.append(new_block)
                    
        repeat_queue = []
        in_repeat_block = False
        current_repeat = 1

    for line in lines:
        if "Repeat" in line and "times" in line:
            flush_repeat_queue()
            current_repeat = int(re.search(r'\d+', line).group())
            in_repeat_block = True
            continue
            
        if line in ["Warm up", "Cool Down"]:
            flush_repeat_queue()
            current_block_type = line
            continue
            
        if "Ramp up" in line or line in ["Active", "Recovery"]:
            flush_repeat_queue()
            current_block_type = None
            continue
            
        # Extract Cadence Targets
        rpm_match = re.search(r'(\d+)(?:-(\d+))?\s*rpm', line, re.IGNORECASE)
        if rpm_match:
            rpm_low = int(rpm_match.group(1))
            rpm_high = int(rpm_match.group(2)) if rpm_match.group(2) else rpm_low
            rpm_mid = int((rpm_low + rpm_high) / 2)
            
            if in_repeat_block and repeat_queue:
                repeat_queue[-1]['cadence'] = rpm_mid
                repeat_queue[-1]['cadence_low'] = rpm_low
                repeat_queue[-1]['cadence_high'] = rpm_high
            elif blocks:
                blocks[-1]['cadence'] = rpm_mid
                blocks[-1]['cadence_low'] = rpm_low
                blocks[-1]['cadence_high'] = rpm_high
            continue
            
        m = re.search(r'(?:(\d+):(\d+)\s*@|(\d+)\s*(min|sec)\s*@)\s*(\d+)(?:-(\d+))?\s*W', line)
        if m:
            if m.group(1) and m.group(2):
                duration = int(m.group(1)) * 60 + int(m.group(2))
            else:
                val = int(m.group(3))
                unit = m.group(4)
                duration = val * 60 if unit == 'min' else val
            
            p_low = float(m.group(5)) / ftp
            p_high = float(m.group(6)) / ftp if m.group(6) else p_low
            p_mid = (p_low + p_high) / 2.0
            
            if current_block_type == "Warm up":
                blocks.append({'zwo_type': 'Warmup', 'duration': duration, 'power_low': p_low, 'power_high': p_high})
                current_block_type = None
            elif current_block_type == "Cool Down":
                flush_repeat_queue()
                blocks.append({'zwo_type': 'Cooldown', 'duration': duration, 'power_low': p_low, 'power_high': p_high})
                current_block_type = None
            else:
                if in_repeat_block:
                    repeat_queue.append({'duration': duration, 'power_mid': p_mid})
                else:
                    blocks.append({'zwo_type': 'SteadyState', 'duration': duration, 'power': p_mid})
                    
    flush_repeat_queue()
    return blocks

# --- THE XML GENERATOR ---
def generate_zwo_string(name, blocks):
    root = ET.Element("workout_file")
    ET.SubElement(root, "author").text = "Workout Builder"
    ET.SubElement(root, "name").text = name
    ET.SubElement(root, "description").text = "Percentage-based structure derived from flat text."
    ET.SubElement(root, "sportType").text = "bike"
    
    workout_xml = ET.SubElement(root, "workout")
    
    for b in blocks:
        el = None
        if b['zwo_type'] == 'Warmup':
            el = ET.SubElement(workout_xml, "Warmup")
            el.set("Duration", str(b['duration']))
            el.set("PowerLow", f"{b['power_low']:.4f}")
            el.set("PowerHigh", f"{b['power_high']:.4f}")
        elif b['zwo_type'] == 'Cooldown':
            el = ET.SubElement(workout_xml, "Cooldown")
            el.set("Duration", str(b['duration']))
            el.set("PowerLow", f"{b['power_low']:.4f}")
            el.set("PowerHigh", f"{b['power_high']:.4f}")
        elif b['zwo_type'] == 'SteadyState':
            el = ET.SubElement(workout_xml, "SteadyState")
            el.set("Duration", str(b['duration']))
            el.set("Power", f"{b['power']:.4f}")
            
        if el is not None and 'cadence' in b:
            el.set("Cadence", str(b['cadence']))
            el.set("CadenceLow", str(b['cadence_low']))
            el.set("CadenceHigh", str(b['cadence_high']))
            
        if b['zwo_type'] == 'IntervalsT':
            el = ET.SubElement(workout_xml, "IntervalsT")
            el.set("Repeat", str(b['repeat']))
            el.set("OnDuration", str(b['on_duration']))
            el.set("OffDuration", str(b['off_duration']))
            el.set("OnPower", f"{b['on_power']:.4f}")
            el.set("OffPower", f"{b['off_power']:.4f}")
            if 'on_cadence' in b:
                el.set("Cadence", str(b['on_cadence']))
                el.set("CadenceLow", str(b['on_cadence_low']))
                el.set("CadenceHigh", str(b['on_cadence_high']))
            if 'off_cadence' in b:
                el.set("CadenceRest", str(b['off_cadence']))
                el.set("CadenceRestLow", str(b['off_cadence_low']))
                el.set("CadenceRestHigh", str(b['off_cadence_high']))
            
    xmlstr = minidom.parseString(ET.tostring(root)).toprettyxml(indent="    ")
    return '\n'.join([line for line in xmlstr.split('\n') if line.strip()])

# --- THE STREAMLIT WEB UI ---
st.set_page_config(page_title="ZWO Generator", page_icon="🚴‍♂️")

st.title("🚴‍♂️ Bulk ZWO Workout Generator")
st.write("Paste your raw workout text below. You can paste multiple workouts at once! Just ensure each one has a Title followed immediately by the phrase `Workout Details`.")

# Input for the anchor FTP
base_ftp = st.number_input("Enter the Base FTP used to generate these numbers:", min_value=100, max_value=500, value=295, step=1)

# The Giant Text Area
raw_paste = st.text_area("Paste Workouts Here:", height=300, placeholder="B BASIC ENDURANCE 1\nWorkout Details\nWarm up\n10 min @ 110-193 W\n...")

if st.button("Generate .zwo Files"):
    if raw_paste.strip():
        workouts_dict = split_pasted_text(raw_paste)
        st.success(f"Successfully identified {len(workouts_dict)} workout(s)!")
        
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
            for workout_name, workout_text in workouts_dict.items():
                parsed_blocks = parse_workout(workout_text, base_ftp)
                zwo_xml = generate_zwo_string(workout_name, parsed_blocks)
                safe_filename = re.sub(r'[^\w\s-]', '', workout_name).strip().replace(' ', '_') + ".zwo"
                zip_file.writestr(safe_filename, zwo_xml)
                
        zip_buffer.seek(0)
        
        st.download_button(
            label="📦 Download All Workouts (.zip)",
            data=zip_buffer,
            file_name="Converted_ZWO_Workouts.zip",
            mime="application/zip"
        )
    else:
        st.warning("Please paste some workout text first!")