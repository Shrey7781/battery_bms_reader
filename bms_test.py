import serial
import time

# --- CONFIGURATION ---
# Using the port Linux found for you
SERIAL_PORT = '/dev/ttyUSB0' 
BAUD_RATE = 115200              

try:
    # Use the defined BAUD_RATE variable here
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
    print(f"--- Connected to {SERIAL_PORT} ---")

    # Request for Slave 01 from your hex log
    poll_msg = bytes([0x01, 0x03, 0x12, 0x00, 0x00, 0x64, 0x41, 0x59])

    while True:
        ser.write(poll_msg)
        time.sleep(0.1) 
        response = ser.read(250)
        
        if response:
            print(f"RX: {response.hex(' ')}")
        else:
            print("No response from BMS. Check wiring A/B.")
            
        time.sleep(2)

except Exception as e:
    print(f"ERROR: {e}")
finally:
    if 'ser' in locals() and ser.is_open:
        ser.close()