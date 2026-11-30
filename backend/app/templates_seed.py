"""Default structured report templates, created on first start. Admins can edit them."""

DEFAULT_TEMPLATES = [
    {
        "name": "CT Chest",
        "modality": "CT",
        "keywords": "chest,thorax,lung,ctpa",
        "findings": """TECHNIQUE: Axial CT images of the chest [with/without] IV contrast.

COMPARISON: [None / date of prior].

LUNGS AND AIRWAYS: [No focal consolidation, mass or suspicious nodule. Airways patent.]
PLEURA: [No pleural effusion or pneumothorax.]
MEDIASTINUM AND HILA: [No lymphadenopathy. Heart size normal. No pericardial effusion.]
VESSELS: [Thoracic aorta normal in caliber. Central pulmonary arteries unremarkable.]
CHEST WALL AND BONES: [No suspicious osseous lesion.]
UPPER ABDOMEN: [Unremarkable within the field of view.]""",
        "impression": "1. [No acute cardiopulmonary abnormality.]",
    },
    {
        "name": "CT Head without contrast",
        "modality": "CT",
        "keywords": "head,brain,skull,cranial",
        "findings": """TECHNIQUE: Non-contrast axial CT of the head.

COMPARISON: [None].

BRAIN PARENCHYMA: [No acute intracranial hemorrhage, mass effect or territorial infarct. Gray-white differentiation preserved.]
VENTRICLES AND EXTRA-AXIAL SPACES: [Normal size and configuration. No extra-axial collection.]
MIDLINE: [No midline shift.]
CALVARIUM AND SKULL BASE: [No fracture.]
PARANASAL SINUSES AND MASTOIDS: [Clear.]""",
        "impression": "1. [No acute intracranial abnormality.]",
    },
    {
        "name": "MRI Brain",
        "modality": "MR",
        "keywords": "brain,head",
        "findings": """TECHNIQUE: Multiplanar multisequence MRI of the brain [with/without] gadolinium.

COMPARISON: [None].

BRAIN PARENCHYMA: [No restricted diffusion. No abnormal signal or enhancement.]
WHITE MATTER: [No significant T2/FLAIR hyperintensities.]
VENTRICLES AND CSF SPACES: [Normal.]
EXTRA-AXIAL: [No collection.]
VASCULAR FLOW VOIDS: [Preserved.]
SELLA, ORBITS, SINUSES: [Unremarkable.]""",
        "impression": "1. [No acute intracranial abnormality.]",
    },
    {
        "name": "US Abdomen complete",
        "modality": "US",
        "keywords": "abdomen,ruq,liver,gallbladder,renal",
        "findings": """TECHNIQUE: Real-time grayscale and color Doppler ultrasound of the abdomen.

LIVER: [Normal size and echotexture. No focal lesion.] Span [ ] cm.
GALLBLADDER: [No stones, wall thickening or pericholecystic fluid. Sonographic Murphy sign negative.]
BILE DUCTS: [CBD [ ] mm. No intrahepatic ductal dilatation.]
PANCREAS: [Visualized portions unremarkable.]
SPLEEN: [Normal size, [ ] cm.]
KIDNEYS: Right [ ] cm, left [ ] cm. [No hydronephrosis, stones or masses.]
AORTA AND IVC: [Normal caliber.]
FREE FLUID: [None.]""",
        "impression": "1. [Normal abdominal ultrasound.]",
    },
    {
        "name": "Chest X-ray",
        "modality": "CR",
        "keywords": "chest,cxr,thorax",
        "findings": """VIEWS: [PA and lateral / AP portable].

COMPARISON: [None].

LINES AND TUBES: [None.]
LUNGS: [Clear. No consolidation or pulmonary edema.]
PLEURA: [No effusion or pneumothorax.]
HEART AND MEDIASTINUM: [Cardiomediastinal silhouette within normal limits.]
BONES AND SOFT TISSUES: [No acute osseous abnormality.]""",
        "impression": "1. [No acute cardiopulmonary process.]",
    },
    {
        "name": "Coronary angiography",
        "modality": "XA",
        "keywords": "cath,coronary,angiography,lca,rca,cardiac",
        "findings": """PROCEDURE: Selective coronary angiography via [right radial / femoral] access.

DOMINANCE: [Right].
LEFT MAIN: [No significant stenosis.]
LAD: [ ]
LEFT CIRCUMFLEX: [ ]
RIGHT CORONARY ARTERY: [ ]
LEFT VENTRICULOGRAPHY: [Not performed / EF [ ]%.]
CONTRAST AND FLUOROSCOPY: [ ] mL, [ ] min, [ ] mGy.
COMPLICATIONS: [None.]""",
        "impression": "1. [ ]\n2. [Plan: ]",
    },
    {
        "name": "NM Whole-body bone scan",
        "modality": "NM",
        "keywords": "bone,whole body,mdp",
        "findings": """RADIOPHARMACEUTICAL: [ ] mCi Tc-99m MDP IV. Whole-body anterior and posterior images at [3] hours.

COMPARISON: [None].

FINDINGS: [Physiologic distribution of radiotracer. No focal abnormal uptake to suggest osseous metastatic disease.]
KIDNEYS AND BLADDER: [Normal visualization.]""",
        "impression": "1. [No scintigraphic evidence of osseous metastatic disease.]",
    },
    {
        "name": "Generic",
        "modality": None,
        "keywords": "",
        "findings": "TECHNIQUE: [ ]\n\nCOMPARISON: [None].\n\nFINDINGS:\n[ ]",
        "impression": "1. [ ]",
    },
]
