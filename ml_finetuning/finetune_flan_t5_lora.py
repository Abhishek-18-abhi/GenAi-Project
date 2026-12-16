"""Optional LoRA Fine-Tuning Pipeline for Summarization (Google Colab / GPU).

Trains a lightweight seq2seq model (google/flan-t5-base) using PEFT LoRA on the
BillSum / scientific summarization dataset so you can benchmark custom-trained
model weights vs. cloud LLM generation in your project report and interviews.

Run on Google Colab (T4 GPU):
    pip install -q transformers datasets peft accelerate evaluate rouge_score
    python finetune_flan_t5_lora.py
"""

from dataclasses import dataclass


@dataclass
class TrainingConfig:
    model_name: str = "google/flan-t5-base"
    dataset_name: str = "billsum"
    train_samples: int = 800
    eval_samples: int = 100
    max_input_length: int = 512
    max_target_length: int = 160
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    learning_rate: float = 3e-4
    batch_size: int = 4
    epochs: int = 3
    output_dir: str = "./flan_t5_pdf_summarizer_lora"


def main() -> None:
    import evaluate
    import torch
    from datasets import load_dataset
    from peft import LoraConfig, TaskType, get_peft_model
    from transformers import (
        AutoModelForSeq2SeqLM,
        AutoTokenizer,
        DataCollatorForSeq2Seq,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
    )

    cfg = TrainingConfig()
    print(f"Loading dataset '{cfg.dataset_name}' and base model '{cfg.model_name}'...")
    dataset = load_dataset(cfg.dataset_name)
    train_ds = dataset["train"].select(range(cfg.train_samples))
    eval_ds = dataset["test"].select(range(cfg.eval_samples))

    tokenizer = AutoTokenizer.from_pretrained(cfg.model_name)
    base_model = AutoModelForSeq2SeqLM.from_pretrained(cfg.model_name)

    def preprocess(batch):
        inputs = ["summarize: " + doc for doc in batch["text"]]
        model_inputs = tokenizer(inputs, max_length=cfg.max_input_length, truncation=True)
        labels = tokenizer(
            text_target=batch["summary"],
            max_length=cfg.max_target_length,
            truncation=True,
        )
        model_inputs["labels"] = labels["input_ids"]
        return model_inputs

    tokenized_train = train_ds.map(preprocess, batched=True, remove_columns=train_ds.column_names)
    tokenized_eval = eval_ds.map(preprocess, batched=True, remove_columns=eval_ds.column_names)

    lora_config = LoraConfig(
        task_type=TaskType.SEQ_2_SEQ_LM,
        r=cfg.lora_r,
        lora_alpha=cfg.lora_alpha,
        lora_dropout=cfg.lora_dropout,
        target_modules=["q", "v"],
    )
    model = get_peft_model(base_model, lora_config)
    model.print_trainable_parameters()

    rouge = evaluate.load("rouge")

    def compute_metrics(eval_pred):
        preds, labels = eval_pred
        decoded_preds = tokenizer.batch_decode(preds, skip_special_tokens=True)
        labels = [[tok if tok != -100 else tokenizer.pad_token_id for tok in row] for row in labels]
        decoded_labels = tokenizer.batch_decode(labels, skip_special_tokens=True)
        scores = rouge.compute(predictions=decoded_preds, references=decoded_labels, use_stemmer=True)
        return {k: round(v * 100, 2) for k, v in scores.items()}

    args = Seq2SeqTrainingArguments(
        output_dir=cfg.output_dir,
        eval_strategy="epoch",
        save_strategy="epoch",
        learning_rate=cfg.learning_rate,
        per_device_train_batch_size=cfg.batch_size,
        per_device_eval_batch_size=cfg.batch_size,
        num_train_epochs=cfg.epochs,
        predict_with_generate=True,
        fp16=torch.cuda.is_available(),
        logging_steps=25,
        report_to="none",
    )

    trainer = Seq2SeqTrainer(
        model=model,
        args=args,
        train_dataset=tokenized_train,
        eval_dataset=tokenized_eval,
        processing_class=tokenizer,
        data_collator=DataCollatorForSeq2Seq(tokenizer, model=model),
        compute_metrics=compute_metrics,
    )

    print("Evaluating zero-shot baseline before LoRA fine-tuning...")
    baseline_metrics = trainer.evaluate()
    print("Baseline metrics:", baseline_metrics)

    trainer.train()
    finetuned_metrics = trainer.evaluate()
    print("Fine-tuned metrics:", finetuned_metrics)

    model.save_pretrained(cfg.output_dir)
    tokenizer.save_pretrained(cfg.output_dir)
    print(f"Saved LoRA adapter and tokenizer to {cfg.output_dir}")


if __name__ == "__main__":
    main()
