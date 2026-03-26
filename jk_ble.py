import asyncio
from bleak import BleakScanner

def callback(device, advertisement_data):
    if device.address == "A4:C1:38:02:53:30":
        print("\n📡 FOUND BMS BROADCAST")
    
        print("Manufacturer Data:", advertisement_data.manufacturer_data)

async def main():
    scanner = BleakScanner(callback)
    await scanner.start()
    print("Scanning for BMS broadcast...")
    await asyncio.sleep(30)
    await scanner.stop()

asyncio.run(main())