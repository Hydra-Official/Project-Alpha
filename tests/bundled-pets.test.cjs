const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),{fileURLToPath}=require('node:url');
const {bundledPets}=require('../src/main/bundled-pets.cjs');
test('bundled sheets resolve from a relocated checkout, including spaces',()=>{
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'orbit moved '));
 try{fs.cpSync(path.join(__dirname,'../assets'),path.join(root,'assets'),{recursive:true});const pets=bundledPets(root);const manifest=JSON.parse(fs.readFileSync(path.join(root,'assets/library/pets.json'),'utf8'));assert.ok(pets.length>0);assert.deepEqual(pets.map(pet=>pet.id),manifest.map(pet=>pet.id));for(const pet of pets){for(const sheet of Object.values(pet.spriteSheets)){const file=fileURLToPath(sheet.sheet);assert.ok(file.startsWith(root+path.sep));assert.ok(fs.existsSync(file));}}}
 finally{fs.rmSync(root,{recursive:true,force:true});}
});
