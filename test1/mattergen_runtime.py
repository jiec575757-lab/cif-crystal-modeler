#!/usr/bin/env python3
"""Executed only by the isolated MatterGen interpreter (Python 3.10)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
import math
import numpy as np

# NumPy 2 removed the old alias. The upstream algorithm uses factorial only;
# assigning the stdlib module preserves its mathematics in this isolated process.
if not hasattr(np, "math"):
    np.math = math

# Official weights use Lightning/OmegaConf metadata saved with pickle. This is
# restricted to the verified Microsoft checkpoint, not arbitrary user uploads.
os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")


def sample(args):
    from mattergen.scripts.generate import main
    composition = json.loads(args.composition) if args.composition else None
    kwargs = dict(output_path=str(args.output), model_path=str(args.model),
                  batch_size=args.batch_size, num_batches=args.batches, seed=args.seed,
                  record_trajectories=False,
                  sampling_config_overrides=[f"sampler_partial.N={args.steps}"],
                  properties_to_condition_on=json.loads(args.properties) if args.properties else None)
    if composition:
        kwargs.update(target_compositions=[composition], sampling_config_name="csp")
    main(**kwargs)


def train(args):
    import hydra
    import torch
    import pytorch_lightning as pl
    from omegaconf import OmegaConf
    from mattergen.diffusion.run import AddConfigCallback
    from mattergen.diffusion.lightning_module import DiffusionLightningModule
    from mattergen.common.data.datamodule import CrystDataModule
    from mattergen.common.data.dataset import CrystalDataset
    from mattergen.common.data.transform import symmetrize_lattice, set_chemical_system_string

    torch.set_num_threads(4); torch.set_float32_matmul_precision("high"); pl.seed_everything(args.seed)
    config = OmegaConf.load(args.pretrained / "config.yaml")
    config.lightning_module.diffusion_module.corruption.pop("discrete_corruptions", None)
    config.lightning_module.diffusion_module.loss_fn.include_atomic_numbers = False
    config.lightning_module.diffusion_module.loss_fn.weights.pop("atomic_numbers", None)
    config.lightning_module.diffusion_module.model.denoise_atom_types = False
    config.lightning_module.optimizer_partial.lr = args.lr
    # torch 2.10 removed the informational `verbose` scheduler argument.
    for scheduler in config.lightning_module.get("scheduler_partials", []):
        scheduler.get("scheduler", {}).pop("verbose", None)
    config.data_module.properties = []
    # CSP fixes atom species and counts. It does not enforce arbitrary symmetry,
    # coordination or text constraints; those are checked downstream.
    model = hydra.utils.instantiate(config.lightning_module)
    checkpoint = torch.load(args.pretrained / "checkpoints" / "last.ckpt", map_location="cpu", weights_only=False)
    pretrained = checkpoint["state_dict"]
    current = model.state_dict()
    copied = {k:v for k,v in pretrained.items() if k in current and current[k].shape == v.shape}
    current.update(copied); model.load_state_dict(current)
    # Saving full resolved config lets the official generator reload this CSP model.
    config.data_module.root_dir = str(args.cache)
    args.output.mkdir(parents=True, exist_ok=True)
    config_dict = OmegaConf.to_container(config, resolve=True)
    OmegaConf.save(config, args.output / "config.yaml")
    transforms = [symmetrize_lattice, set_chemical_system_string]
    train_data = CrystalDataset.from_cache_path(str(args.cache / "train"), transforms=transforms, properties=[])
    val_data = CrystalDataset.from_cache_path(str(args.cache / "val"), transforms=transforms, properties=[])
    data = CrystDataModule(train_dataset=train_data, val_dataset=val_data, test_dataset=val_data,
                          batch_size=OmegaConf.create({"train": args.batch_size, "val": args.batch_size}),
                          num_workers=OmegaConf.create({"train": 0, "val": 0}))
    logger = pl.loggers.CSVLogger(str(args.output), name="metrics")
    ckpt = pl.callbacks.ModelCheckpoint(dirpath=str(args.output / "checkpoints"),
                                       save_last=True, save_top_k=1, monitor="loss_val", mode="min")
    class TrainingProgress(pl.Callback):
        def on_train_batch_end(self, trainer, module, outputs, batch, batch_idx):
            if batch_idx % 200 == 0:
                loss = outputs["loss"] if isinstance(outputs, dict) else outputs
                progress = {"epoch": trainer.current_epoch, "batch": batch_idx,
                            "global_step": trainer.global_step,
                            "loss": float(loss.detach().cpu()), "elapsed_seconds": time.time()-started}
                (args.output / "progress.json").write_text(json.dumps(progress, indent=2))
                print(json.dumps(progress), flush=True)
    callbacks = [ckpt, AddConfigCallback(config_dict), TrainingProgress(),
                 pl.callbacks.EarlyStopping(monitor="loss_val", patience=3)]
    trainer = pl.Trainer(accelerator="gpu", devices=1, logger=logger, callbacks=callbacks,
                         max_epochs=args.epochs, max_steps=args.max_steps,
                         gradient_clip_val=.5, gradient_clip_algorithm="value",
                         precision="32-true", accumulate_grad_batches=args.accumulate,
                         limit_val_batches=args.val_batches,
                         log_every_n_steps=10, enable_progress_bar=False, num_sanity_val_steps=2)
    started = time.time()
    trainer.fit(model, datamodule=data, ckpt_path=str(args.resume) if args.resume else None)
    report = {"mode": "CSP fine-tuning initialized from official mattergen_base",
              "train_records": len(train_data), "val_records": len(val_data),
              "global_step": trainer.global_step, "epochs_finished": trainer.current_epoch,
              "seconds": time.time()-started, "batch_size": args.batch_size,
              "gradient_accumulation": args.accumulate, "pretrained_tensors_loaded": len(copied),
              "total_model_tensors": len(current), "torch": torch.__version__,
              "device": torch.cuda.get_device_name(0), "val_batch_limit": args.val_batches,
              "metrics": {k: float(v.detach().cpu()) for k,v in trainer.callback_metrics.items()},
              "scope": "initial local CSP fine-tuning experiment; not evidence of universal text-to-crystal accuracy"}
    (args.output / "training_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def evaluate(args):
    import hydra
    import torch
    import pytorch_lightning as pl
    from omegaconf import OmegaConf
    from torch.utils.data import DataLoader
    from mattergen.common.data.dataset import CrystalDataset
    from mattergen.common.data.collate import collate
    from mattergen.common.data.transform import symmetrize_lattice, set_chemical_system_string

    torch.set_num_threads(4);torch.set_float32_matmul_precision("high");pl.seed_everything(args.seed)
    config=OmegaConf.load(args.model / "config.yaml")
    model=hydra.utils.instantiate(config.lightning_module)
    weights_path=(args.initial_weights or args.model / "checkpoints" / "last.ckpt")
    weights=torch.load(weights_path,map_location="cpu",weights_only=False)["state_dict"]
    current=model.state_dict();copied={k:v for k,v in weights.items() if k in current and current[k].shape==v.shape}
    current.update(copied);model.load_state_dict(current)
    dataset=CrystalDataset.from_cache_path(str(args.cache),transforms=[symmetrize_lattice,set_chemical_system_string],properties=[])
    loader=DataLoader(dataset,batch_size=args.batch_size,num_workers=0,collate_fn=collate)
    trainer=pl.Trainer(accelerator="gpu",devices=1,logger=False,enable_checkpointing=False,
                       enable_progress_bar=False,limit_val_batches=args.max_batches)
    results=trainer.validate(model,dataloaders=loader,verbose=False)
    report={"records":len(dataset),"batch_limit":args.max_batches,"batch_size":args.batch_size,
            "seed":args.seed,"checkpoint":str(weights_path),"metrics":results[0],
            "scope":"held-out diffusion loss under fixed-composition CSP configuration; not structure recovery accuracy"}
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest="action", required=True)
    s = sub.add_parser("sample"); s.add_argument("--model", type=Path, required=True); s.add_argument("--output", type=Path, required=True)
    s.add_argument("--steps", type=int, default=1000); s.add_argument("--batch-size", type=int, default=2)
    s.add_argument("--batches", type=int, default=1); s.add_argument("--composition"); s.add_argument("--properties"); s.add_argument("--seed",type=int,default=20261012)
    t = sub.add_parser("train"); t.add_argument("--pretrained", type=Path, required=True); t.add_argument("--cache",type=Path,required=True)
    t.add_argument("--output",type=Path,required=True); t.add_argument("--epochs",type=int,default=3); t.add_argument("--max-steps",type=int,default=-1)
    t.add_argument("--batch-size",type=int,default=2); t.add_argument("--accumulate",type=int,default=4); t.add_argument("--val-batches",type=int,default=100)
    t.add_argument("--lr",type=float,default=1e-5);t.add_argument("--seed",type=int,default=20261012);t.add_argument("--resume",type=Path)
    e=sub.add_parser("evaluate");e.add_argument("--model",type=Path,required=True);e.add_argument("--cache",type=Path,required=True)
    e.add_argument("--output",type=Path,required=True);e.add_argument("--initial-weights",type=Path)
    e.add_argument("--batch-size",type=int,default=2);e.add_argument("--max-batches",type=int,default=10000);e.add_argument("--seed",type=int,default=20261012)
    args=p.parse_args(); {"sample":sample,"train":train,"evaluate":evaluate}[args.action](args)
