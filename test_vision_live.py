import asyncio
import os
import glob
import logging
from dotenv import load_dotenv

# Activa logging para ver el comportamiento de la cascada
logging.basicConfig(level=logging.INFO, format='%(message)s')

os.chdir(os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from app.vision.factory import create_vision_provider
from app.config import Config

async def main():
    config = Config()

    
    # Verifica la API Key de Qwen
    qwen_key = os.getenv('QWEN_API_KEY', '')
    if not qwen_key:
        print("\n[ERROR] QWEN_API_KEY no está configurada en test-kimi/.env\n")
        return

    provider = create_vision_provider(config)
    if not provider:
        print("[ERROR] No se pudo instanciar el proveedor de visión.")
        return

    fast_model = os.getenv('QWEN_FAST_MODEL', 'qwen-vl-max')
    plus_model = os.getenv('QWEN_PLUS_MODEL', 'qwen-vl-plus')
    print(f"=== TEST DE VISION EN CASCADA ===")
    print(f"  Modelo rápido : {fast_model}")
    print(f"  Modelo plus   : {plus_model}")
    print(f"  Umbral cascade: {os.getenv('CASCADE_CONFIDENCE_THRESHOLD', '0.85')}")

    
    # Buscamos alguna captura de prueba en artifacts/ 
    # asumiendo que guardaste algunas para probar
    artifacts_dir = "artifacts"
    if not os.path.exists(artifacts_dir):
        print(f"[!] No existe la carpeta {artifacts_dir}. Por favor coloca al menos 2 imágenes para comparar.")
        return
        
    images = glob.glob(os.path.join(artifacts_dir, "*.png")) + glob.glob(os.path.join(artifacts_dir, "*.jpg"))
    if len(images) < 2:
        print(f"[!] Necesitas al menos 2 imágenes en {artifacts_dir} (ej. result1.png, result2.png).")
        return

    img1 = images[0]
    img2 = images[1]
    ref = images[2] if len(images) > 2 else None

    prompt = "Test prompt: A futuristic cybernetic tiger, high detail, unreal engine 5 render, cinematic lighting."
    criteria = ["Subject: cybernetic tiger", "Style: unreal engine 5, cinematic"]
    
    print(f"\nPrompt: {prompt}")
    print(f"Comparando: {img1} vs {img2}")
    if ref:
        print(f"Con referencia: {ref}")
        
    print("\nAnalizando... (esto puede tardar unos segundos)\n")
    
    try:
        import base64
        with open(img1, "rb") as f:
            b64_1 = base64.b64encode(f.read()).decode('utf-8')
        with open(img2, "rb") as f:
            b64_2 = base64.b64encode(f.read()).decode('utf-8')
            
        b64_ref = None
        if ref:
            with open(ref, "rb") as f:
                b64_ref = base64.b64encode(f.read()).decode('utf-8')

        result = await provider.analyze_task_from_b64(prompt, criteria, b64_1, b64_2, b64_ref)
        print("=== RESULTADO ===")
        print(f"Mejor opción: {result.suggested_answer}")
        print(f"Confianza: {result.confidence}")
        print(f"Tiempo: {result.processing_time_ms:.0f}ms")
        print("\nRazonamiento detallado:\n")
        print(result.reasoning)
        
    except Exception as e:
        print(f"[ERROR] {repr(e)}")
    finally:
        await provider.close()

if __name__ == '__main__':
    asyncio.run(main())
