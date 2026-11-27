#!/bin/bash
# Train the Yogesh + Partner likeness LoRA for Z-Image Turbo, on yGPT's RTX 3090. All local.
# Guard: never run within 2 hours of the 07:00 JST comic (= 22:00 UTC), and stop before it.
set -u
cd "$(dirname "$0")"
H=$(date -u +%H)
if [ "$H" -ge 16 ] && [ "$H" -le 22 ]; then echo "too close to the morning comic (07:00 JST); not starting"; exit 0; fi
export HF_HOME=$HOME/day-comic/cache HF_HUB_OFFLINE=1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
# stop automatically at 20:00 UTC (05:00 JST) if still running
( while true; do [ "$(date -u +%H)" = "16" ] && pkill -f "[t]rain_dreambooth_lora_z_image.py" && echo "stopped for the morning comic"; sleep 60; done ) &
GUARD=$!
../.venv/bin/accelerate launch --num_processes 1 --mixed_precision bf16 train_dreambooth_lora_z_image.py \
  --pretrained_model_name_or_path /home/ygpt/day-comic/cache/hub/models--Tongyi-MAI--Z-Image-Turbo/snapshots/f332072aa78be7aecdf3ee76d5c247082da564a6/ \
  --dataset_name "$PWD/data" --caption_column text --image_column image \
  --output_dir "$PWD/out" \
  --instance_prompt "a photo of ykm man and tnv woman" \
  --resolution 768 --random_flip \
  --train_batch_size 1 --gradient_accumulation_steps 2 --gradient_checkpointing \
  --cache_latents --offload \
  --rank 16 --lora_alpha 16 \
  --learning_rate 1e-4 --lr_scheduler constant --lr_warmup_steps 0 \
  --max_train_steps 1200 --checkpointing_steps 400 --checkpoints_total_limit 3 \
  --use_8bit_adam --mixed_precision bf16 \
  --seed 7 --skip_final_inference --report_to tensorboard
RC=$?
kill $GUARD 2>/dev/null
echo "training finished rc=$RC"
