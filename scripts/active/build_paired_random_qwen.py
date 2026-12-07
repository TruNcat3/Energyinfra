#!/usr/bin/env python3
"""Matched random Qwen2.5-7B blocks with compact/full vocabulary sizes.

Each tensor has its own deterministic seed, so expanding the embeddings does
not change all subsequent transformer weights. Includes reference Q/K/V biases.
Tokenizer vocabulary remains synthetic; this is a fixed-token compute probe.
"""
import gc
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))


def build_pair(directory,seed=20260604):
    import numpy as np
    import llama_cpp
    from gguf import GGUFWriter,LlamaFileType
    from create_random_gguf import build_qwen2_tokens,qwen2_special_ids
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    outputs={}
    for vocab in (32768,152064):
        output=directory/f'Qwen2.5-random-paired-v{vocab}-Q4_K_M.gguf'
        metadata=output.with_suffix('.json')
        expected=dict(protocol='paired-qwen-random-v1',seed=seed,vocab_size=vocab,
                      tensor_seed='sha256(seed:name)',qkv_bias='zeros',tokenizer='synthetic',
                      producer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      tokenizer_helper_sha256=hashlib.sha256((ROOT/'scripts/create_random_gguf.py').read_bytes()).hexdigest())
        if output.exists():
            if not metadata.exists() or json.loads(metadata.read_text())['construction']!=expected:
                raise RuntimeError(f'Refusing to replace existing model: {output}')
            outputs[str(vocab)]=str(output.resolve())
            continue
        if shutil.disk_usage(directory).free<30*1024**3:
            raise RuntimeError('Need at least 30 GiB free disk for model construction')
        source=directory/f'{output.stem}.source-f16.gguf'
        temporary=directory/f'{output.stem}.building.gguf'
        if source.exists() or temporary.exists():
            raise RuntimeError('Interrupted construction files exist; choose a new model directory')
        print(f'Building paired random model: vocab={vocab}, output={output}',flush=True)
        writer=GGUFWriter(str(source),'qwen2')
        writer.add_name(f'Paired random Qwen2.5 vocab {vocab}')
        writer.add_description('Full Qwen2.5 transformer shape; synthetic tokenizer; per-tensor seeded weights')
        for method,value in [('context_length',32768),('embedding_length',3584),('block_count',28),
                             ('feed_forward_length',18944),('head_count',28),('head_count_kv',4),
                             ('rope_dimension_count',128),('rope_freq_base',1000000.0),('layer_norm_rms_eps',1e-6),
                             ('parallel_residual',False),('causal_attention',True)]:
            getattr(writer,'add_'+method)(value)
        writer.add_file_type(int(LlamaFileType.MOSTLY_F16))
        writer.add_quantization_version(2)
        tokens,scores,types=build_qwen2_tokens(vocab)
        writer.add_tokenizer_model('gpt2')
        writer.add_tokenizer_pre('qwen2')
        writer.add_token_list(tokens)
        writer.add_token_scores(scores)
        writer.add_token_types(types)
        writer.add_token_merges(['a b'])
        bos,_,eos=qwen2_special_ids(vocab)
        writer.add_bos_token_id(bos)
        writer.add_eos_token_id(eos)
        writer.add_unk_token_id(bos)
        writer.add_add_bos_token(False)
        writer.add_add_eos_token(False)
        shapes={}
        def tensor(name,shape,kind='random'):
            shapes[name]=list(shape)
            if kind=='norm':
                values=np.ones(shape,dtype=np.float32)
            elif kind=='bias':
                values=np.zeros(shape,dtype=np.float32)
            else:
                tensor_seed=int.from_bytes(hashlib.sha256(f'{seed}:{name}'.encode()).digest()[:8],'little')
                rng=np.random.default_rng(tensor_seed)
                values=(rng.standard_normal(shape,dtype=np.float32)*np.float32(.02)).astype(np.float16)
            writer.add_tensor(name,values)
        tensor('token_embd.weight',(vocab,3584))
        for layer in range(28):
            prefix=f'blk.{layer}'
            tensor(prefix+'.attn_norm.weight',(3584,),'norm')
            for name,width in [('attn_q',3584),('attn_k',512),('attn_v',512)]:
                tensor(prefix+'.'+name+'.weight',(width,3584))
                tensor(prefix+'.'+name+'.bias',(width,),'bias')
            tensor(prefix+'.attn_output.weight',(3584,3584))
            tensor(prefix+'.ffn_norm.weight',(3584,),'norm')
            for name,shape in [('ffn_gate',(18944,3584)),('ffn_down',(3584,18944)),('ffn_up',(18944,3584))]:
                tensor(prefix+'.'+name+'.weight',shape)
            print(f'vocab={vocab} layer={layer+1}/28',flush=True)
        tensor('output_norm.weight',(3584,),'norm')
        tensor('output.weight',(vocab,3584))
        writer.write_header_to_file()
        writer.write_kv_data_to_file()
        writer.write_tensors_to_file()
        writer.close()
        del writer
        gc.collect()
        params=llama_cpp.llama_model_quantize_default_params()
        params.ftype=int(LlamaFileType.MOSTLY_Q4_K_M)
        params.nthread=4
        params.quantize_output_tensor=True
        if llama_cpp.llama_model_quantize(str(source).encode(),str(temporary).encode(),params)!=0:
            raise RuntimeError('GGUF quantization failed')
        temporary.replace(output)
        metadata.write_text(json.dumps(dict(construction=expected,tensor_shapes=shapes,
                                            parameters=sum(__import__('math').prod(s) for s in shapes.values())),indent=2)+'\n')
        source.unlink()  # Only our own successfully converted temporary source.
        outputs[str(vocab)]=str(output.resolve())
        print(f'Model complete: {output}',flush=True)
    return outputs
