import torch, time
from transformers import AutoProcessor, Qwen3_5ForConditionalGeneration
from PIL import Image
M='models/OvisOCR2'
dev = 'mps'
t0=time.time()
proc = AutoProcessor.from_pretrained(M)
model = Qwen3_5ForConditionalGeneration.from_pretrained(M, dtype=torch.float32).to(dev).eval()
print(f'load {time.time()-t0:.1f}s  dev={dev}')
im = Image.open('待識別資料/截圖 2026-09-02 晚上8.57.16.png').convert('RGB')
im = im.crop((1390,264,2049,422))  # 功德主姓名 area
im.save('out/_smoke_crop.png')
msgs=[{"role":"user","content":[{"type":"image","image":im},{"type":"text","text":"Read all text in this image."}]}]
inputs = proc.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors='pt').to(dev)
t0=time.time()
with torch.no_grad():
    out = model.generate(**inputs, max_new_tokens=64, do_sample=False)
gen = out[0][inputs['input_ids'].shape[1]:]
print('GEN:', repr(proc.decode(gen, skip_special_tokens=True)))
print(f'{time.time()-t0:.1f}s')
