import ast
import os
import numpy as np
from configparser import ConfigParser
from cosmic.consts import BPP_COLUMNS, BCM_COLUMNS

__all__ = ["parse_inifile"]

def _eval_div_only(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval_div_only(node.operand)
        if not isinstance(v, (int, float)):
            raise ValueError("Unary +/- only allowed on numbers")
        return +v if isinstance(node.op, ast.UAdd) else -v

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _eval_div_only(node.left)
        right = _eval_div_only(node.right)
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            raise ValueError("Division operands must be numeric")
        return left / right

    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_div_only(elt) for elt in node.elts]

    if isinstance(node, ast.Expr):
        return _eval_div_only(node.value)

    raise ValueError(f"Unsupported construct: {ast.dump(node, include_attributes=False)}")

def parse_inifile(ini_file):
    """Parse BackPop and COSMIC configurations from an ini file

    Parameters
    ----------
    ini_file : str
        Path to the ini file

    Returns
    -------
    config : dict
        Dictionary of BackPop configuration parameters
    flags : dict
        Dictionary of BSE flags
    SSEDict: dict
        Dictionary of SSE flags and paths
    obs : dict
        Dictionary of observations with keys "mean", "sigma", "name", and "out_name"
    var : dict
        Dictionary of variable parameters with keys "min", "max", and "name"
    fixed : dict
        Dictionary of fixed parameters with parameter names as keys and values as values
        
    Raises
    ------
    os error
        If paths to hydrogen or helium tracks do not exist
    
    ValueError
        If provided observational m1 mean is < m2 mean

    ValueError
        If 'bpp_columns' or 'bcm_columns' provided are not in BPP_COLUMNS or BCM_COLUMNS 
        and 'bpp_columns' do not include the observable constraints
    """
    config_file = ConfigParser()
    config_file.optionxform = str 
    config_file.read(ini_file)
    config_dict = {section: dict(config_file.items(section)) for section in config_file.sections()}

    config = config_dict["backpop"]
    for k in ["n_threads", "n_eff", "n_live"]:
        config[k] = int(config[k])
    for k in ["verbose", "resume", "use_bcm"]:
        config[k] = config[k].lower() in ["true", "1", "yes"]
        
    for k, default in [("timeout", np.inf), ("timeout_margin", 1800.0)]:
        val = config.get(k, default)
        config[k] = default if str(val).strip().lower() in ("", "none") else float(val)

    if config["timeout_margin"] >= config["timeout"]:
        raise ValueError(f"timeout_margin ({config['timeout_margin']:.0f} s) must be smaller than "
                         f"timeout ({config['timeout']:.0f} s)")
        
    # make sure all flags are the correct type
    flags = config_dict["bse"]
    for k, v in flags.items():
        flags[k] = _eval_div_only(ast.parse(v, mode='eval').body)
    for k, v in config_dict["rand_seed"].items():
        flags["randomseed"] = _eval_div_only(ast.parse(v, mode='eval').body)
    
    # set SSE dictionary
    sse = config_dict["sse"]
    if sse["stellar_engine"] == "metisse":

        # check hydrogen and helium paths exist
        assert os.path.exists(sse["path_to_tracks"]), f'{sse["path_to_tracks"]} does not exist!'
        assert os.path.exists(sse["path_to_he_tracks"]), f'{sse["path_to_he_tracks"]} does not exist!'

        SSEDict = config_dict["sse"]
        for k, v in SSEDict.items():
            if k == 'z_accuracy_limit':
                SSEDict[k] = float(v)
            else:
                SSEDict[k] = v
    else:
        SSEDict = {'stellar_engine': 'sse'}

    # convert ini file inputs to observations, variables, and fixed parameters
    obs = {
        "mean": [],
        "sigma": [],
        "name": [],
        "log": [],
        "out_name": []
    }
    var = {
        "min": [],
        "max": [],
        "name": [],
        "log": []
    }
    fixed = {}
    for k in config_dict:
        if k.startswith("backpop.var::"):
            var_name = k.split("backpop.var::")[-1]
            var["name"].append(var_name)
            var["min"].append(float(config_dict[k]["min"].strip()))
            var["max"].append(float(config_dict[k]["max"].strip()))
            var["log"].append(config_dict[k].get("log", "False").strip().lower() == "true")
        if k.startswith("backpop.obs::"):
            obs_name = k.split("backpop.obs::")[-1]
            obs["name"].append(obs_name)
            obs["out_name"].append(config_dict[k]["out_name"])
            obs["mean"].append(float(config_dict[k]["mean"].strip()))
            obs["sigma"].append(float(config_dict[k]["sigma"].strip()))
            obs["log"].append(config_dict[k].get("log", "False").strip().lower() == "true")
        if k.startswith("backpop.fixed::"):
            fixed_name = k.split("backpop.fixed::")[-1]
            fixed[fixed_name] = float(config_dict[k]["value"].strip())

    # enforce m1 > m2 COSMIC convention
    # if "m1" and "m2" in obs["name"]:
    #     if float(config_dict["backpop.obs::m1"]["mean"].strip()) < float(config_dict["backpop.obs::m2"]["mean"].strip()):
    #         raise ValueError('m1 must be > m2 by convention. '
    #                         'Your observational means are '
    #                         f'm1 = {config_dict["backpop.obs::m1"]["mean"]} and m2 = {config_dict["backpop.obs::m2"]["mean"]}.')
    
    for col_key, col_defaults, col_type in [("bpp_columns", BPP_COLUMNS, "BPP"),
                                            ("bcm_columns", BCM_COLUMNS, "BCM")]:
        if config[col_key] != "" and config[col_key].lower() != "none":
            config[col_key] = ast.literal_eval(config[col_key])
            # check column names are found in the appropriate columns
            for col in config[col_key]:
                if col not in col_defaults:
                    raise ValueError(f'Invalid column name: {col}. '
                                     f'Not found in {col_type} columns: {col_defaults}')
                
            # check columns include observables
            for obs_name in obs["out_name"]:
                if obs_name not in config[col_key]:
                    raise ValueError(f'Missing column: {obs_name}. You must provide {col_type} column names '
                                     f'that match observables: {obs["out_name"]}')
        else:
            config[col_key] = col_defaults
    
    if config["n_bpp_rows"] != "" and config["n_bpp_rows"].lower() != "none":
        config["n_bpp_rows"] = int(config["n_bpp_rows"])
    else:
        config["n_bpp_rows"] = 35

    return config, flags, SSEDict, obs, var, fixed